"""Read-only previews. Confirmation freezes a copy and consumes the chosen aliases."""

import calendar
import hashlib
import json
from collections import Counter, defaultdict
from datetime import date
from itertools import groupby, zip_longest

from pydantic import ValidationError

from moneymap.domain.cash_month import PlannedIdentity
from moneymap.domain.commitment import TITLE_LIMIT, SourceSelection
from moneymap.domain.errors import DomainConflictError, DomainValidationError
from moneymap.domain.scenario import ACTUAL_SCENARIO_ID

from .installments import list_plans
from .krw_reporting import KRW_TRANSACTION
from .rules import SqliteRecurringRuleRepository

OUTFLOW_ACCOUNTS = """
    SELECT a.id FROM accounts a
    WHERE a.type IN ('asset','liability') AND a.currency='KRW' AND a.is_system=0
      AND a.is_placeholder=0
      AND (a.archived=0 OR EXISTS (
          SELECT 1 FROM commitments c WHERE c.id=:retained_id AND c.account_id=a.id
      ))
      AND NOT EXISTS (SELECT 1 FROM accounts child WHERE child.parent_id=a.id)
"""


def _materialized_outflows(conn, start, end):
    postings = conn.execute(
        f"""SELECT t.id,t.edit_version,t.source_rule_id,t.date,t.description,p.account_id,p.amount,a.type,a.is_system
            FROM transactions t JOIN postings p ON p.txn_id=t.id JOIN accounts a ON a.id=p.account_id
            WHERE t.scenario_id=? AND t.posted=1 AND t.source_rule_id IS NOT NULL
              AND t.date BETWEEN ? AND ? AND {KRW_TRANSACTION}
            ORDER BY t.source_rule_id,t.date,t.id,p.id""",
        (ACTUAL_SCENARIO_ID, start.isoformat(), end.isoformat()),
    )
    for occurrence, legs in groupby(postings, lambda p: (p["source_rule_id"], p["date"])):
        rows = list(legs)
        # Archiving one of several banks must not reduce the posted total.
        outflows = [
            p for p in rows if p["amount"] < 0 and p["type"] in ("asset", "liability") and not p["is_system"]
        ]
        if not outflows:
            continue
        # A split still represents one rule occurrence. Never attribute the
        # entire payment to an arbitrary bank or card when either side is split.
        credits = {p["account_id"] for p in outflows}
        debits = {p["account_id"] for p in rows if p["amount"] > 0}
        bank = next(iter(credits)) if len(credits) == 1 else None
        destination = next(iter(debits)) if len(debits) == 1 else None
        total = sum(-p["amount"] for p in outflows)
        cards = Counter()
        if destination is None:
            for p in rows:
                if p["amount"] > 0 and p["type"] == "liability" and not p["is_system"]:
                    cards[p["account_id"]] += p["amount"]
        split = None
        if sum(row["amount"] > 0 for row in rows) > 1:
            split = dict(
                txn=rows[0]["id"],
                revision=rows[0]["edit_version"],
                postings=sorted((row["account_id"], row["amount"]) for row in rows),
            )
        yield occurrence, rows[0]["description"], total, destination, bank, cards, split


def _option(key, kind, source, day, title, amount, *, debit, credit, cards=None):
    return dict(
        key=key,
        kind=kind,
        source_id=str(source),
        due_date=day,
        title=title.strip()[:TITLE_LIMIT].rstrip() or f"일정 #{source}",
        amount=str(amount),
        account_id=credit,
        to_account_id=debit,
        split_cards=[
            (card, str(share)) for card, share in sorted((cards or {}).items())
        ],
    )


def _token(policy, options):
    return hashlib.sha256(
        json.dumps([policy, options], sort_keys=True).encode()
    ).hexdigest()


def request_digest(command):
    return hashlib.sha256(command.model_dump_json().encode()).hexdigest()


def _matches_receipt(source, token):
    day = source["occurrence_date"]
    kind = source["source_kind"]
    chosen = f"{kind}/{source['source_id']}"
    if kind == "recurring_rule":
        chosen += f"/{day}"
    elif kind == "planned":
        chosen = source["occurrence_key"]
    try:
        command = SourceSelection(
            request_id=source["request_id"],
            version=0,
            month=day[:7],
            source_key=chosen,
            token=token,
        )
    except ValidationError:
        return False
    return request_digest(command) == source["payload_hash"]


def verified_evidence(source):
    evidence = source["planned_evidence"]
    if isinstance(evidence, str) and _matches_receipt(
        source, hashlib.sha256(evidence.encode()).hexdigest()
    ):
        return json.loads(evidence)
    return {}


def verified_planned_identity(source, postings):
    """Only the first selection receipt can attest the original planned posting."""
    if not source["request_id"]:
        return None
    key = source["occurrence_key"]
    day = source["planned_date"]
    if source["planned_evidence"] is not None:
        original = verified_evidence(source)
        if (
            original.get("key") != key
            or original.get("day") != source["occurrence_date"]
        ):
            return None
        return PlannedIdentity(
            original["account"],
            original["amount"],
            tuple(map(tuple, original["postings"])),
        )
    if (
        source["source_kind"] != "planned"
        or source["to_account_id"] is None
        or day != source["occurrence_date"]
    ):
        return None
    for account, value in postings:
        if value >= 0 or account != source["account_id"]:
            continue
        option = _option(
            key,
            "planned",
            source["planned_id"],
            day,
            source["planned_title"],
            -value,
            debit=source["to_account_id"],
            credit=account,
        )
        if _matches_receipt(source, _token("match", [option])):
            return PlannedIdentity(account, -value, ())
    return None


def candidates(
    conn, month, *, as_of=None, consumed_plans=None, planned_ids=None, ancestors=()
):
    groups = _candidate_groups(
        conn,
        month,
        as_of=as_of,
        consumed_plans=consumed_plans,
        planned_ids=planned_ids,
        ancestors=ancestors,
    )
    return [group for group, _ in groups]


def _candidate_token(policy, options, plans, automatic_splits):
    planned = next((item for item in options if item["kind"] == "planned"), None)
    automatic = next(
        (
            automatic_splits[item["key"]]
            for item in options
            if item["key"] in automatic_splits
        ),
        None,
    )
    if not planned and not automatic:
        return _token(policy, options), None
    if planned:
        revision, postings = plans[planned["source_id"]]
        proof = dict(
            group=_token((policy, revision), options),
            key=planned["key"],
            day=planned["due_date"],
            account=planned["account_id"],
            amount=int(planned["amount"]),
            postings=postings,
        )
    else:
        proof = dict(group=_token(policy, options))
    if automatic:
        proof["automatic"] = automatic
    evidence = json.dumps(proof, separators=(",", ":"))
    return hashlib.sha256(evidence.encode()).hexdigest(), evidence


def _candidate_groups(
    conn, month, *, as_of=None, consumed_plans=None, planned_ids=None, ancestors=()
):
    year, number = map(int, month.split("-"))
    if not year:
        raise DomainValidationError("조회 연도를 확인하세요")
    start = date(year, number, 1)
    end = date(year, number, calendar.monthrange(year, number)[1])
    used = set()
    buckets = defaultdict(lambda: defaultdict(list))
    bills = defaultdict(int)
    unpaired = defaultdict(Counter)
    card_dates = set()

    def record_bill(day, bank, destination, amount, cards):
        if destination is not None:
            bills[day, bank, destination] += amount
            card_dates.add((day, destination))
            return
        # Preserve conflicts if an edit reduces the total below the known
        # card shares. There is no reliable way to apportion the shortfall.
        covered = sum(cards.values()) <= amount
        for card, share in cards.items():
            card_dates.add((day, card))
            if covered:
                bills[day, bank, card] += share

    # Consumed rules contribute only through the schedule that the user
    # confirmed. Its due date, account and amount can change independently.
    splits = defaultdict(dict)
    for key, card, amount in conn.execute("SELECT occurrence_key,card_id,amount FROM commitment_card_splits"):
        splits[key][card] = amount
    for saved in conn.execute("""
        SELECT s.occurrence_key, s.rule_id, s.to_account_id, c.due_date, c.account_id, c.amount
        FROM commitment_sources s JOIN commitments c ON c.id=s.commitment_id
    """):
        if consumed_plans is None or not saved["occurrence_key"].startswith("planned/"):
            used.add(saved["occurrence_key"])
        if saved["rule_id"] is not None:
            record_bill(
                saved["due_date"],
                saved["account_id"],
                saved["to_account_id"],
                saved["amount"],
                splits[saved["occurrence_key"]],
            )

    def add(
        kind,
        source,
        day,
        title,
        amount,
        debit,
        credit,
        leg=None,
        *,
        policy="match",
        match_amount=None,
        cards=None,
    ):
        key = f"{kind}/{source}" + (f"/{day}" if kind == "recurring_rule" else "")
        if leg is not None:
            key += f"/{leg}"
        if key in used or not 0 < amount < 2**63:
            return
        if kind == "recurring_rule":
            record_bill(day, credit, debit, amount, cards or {})
            if debit is not None:
                unpaired[day, credit, debit][amount] += 1
        buckets[day, credit, debit, match_amount or amount, policy][kind].append(
            _option(
                key,
                kind,
                source,
                day,
                title,
                amount,
                debit=debit,
                credit=credit,
                cards=cards,
            )
        )

    accounts = {r[0] for r in conn.execute(OUTFLOW_ACCOUNTS, {"retained_id": None})}
    # A materialized rule owns the historical amount, account pair and date.
    # Current rules may since have changed schedule, accounts or description.
    generated = set()
    posted_through = min(end, as_of) if as_of else end
    outflows = _materialized_outflows(conn, start, posted_through)
    automatic_splits = {}
    for occurrence, title, amount, debit, credit, cards, split in outflows:
        generated.add(occurrence)
        if split:
            automatic_splits[f"recurring_rule/{occurrence[0]}/{occurrence[1]}"] = split
        add(
            "recurring_rule",
            *occurrence,
            title,
            amount,
            debit,
            credit if credit in accounts else None,
            cards=cards,
        )

    rules = SqliteRecurringRuleRepository(conn).find_by_scenario(ACTUAL_SCENARIO_ID, krw_only=True)
    for rule in rules:
        if rule.from_account_id in accounts:
            days = rule.schedule.occurrences(max(start, rule.start_date), min(end, rule.end_date or end))
            try:
                for day in days:
                    if (
                        rule.last_materialized
                        and day <= min(rule.last_materialized, posted_through)
                    ) or (
                        rule.id,
                        day.isoformat(),
                    ) in generated:
                        continue
                    add(
                        "recurring_rule",
                        rule.id,
                        day.isoformat(),
                        rule.description,
                        rule.amount.amount,
                        rule.to_account_id,
                        rule.from_account_id,
                    )
            except (OverflowError, ValueError):
                # At date.max the recurrence iterator cannot advance to the next week/month.
                if end != date.max:
                    raise
    # list_plans checks signatures and capacity across all purchases. Also
    # check the actual historical bills, which may differ from today's rules.
    plans = list_plans(conn, as_of)["plans"]
    included = defaultdict(int)
    for plan in plans:
        if plan["projection_mode"] == "included":
            for row in plan["installments"]:
                pair = row["due_date"], plan["cash_account_id"], plan["card_account_id"]
                included[pair] += row["unpaid_total"]

    for plan in plans:
        cash, card = plan["cash_account_id"], plan["card_account_id"]
        mode = plan["projection_mode"]
        needs_review = plan["needs_projection_decision"]
        # Mirror the action buttons in Installments.tsx. An old bill can
        # remain in the ledger after its rule has left the plan window.
        can_decide = needs_review or bool(plan["conflicting_rules"])
        for row in plan["installments"]:
            day, amount = row["due_date"], row["unpaid_total"]
            if day[:7] != month or not amount or cash not in accounts or f"installment/{row['id']}" in used:
                continue
            pair = day, cash, card
            policy = "match"
            match_amount = amount
            if mode == "separate" and not needs_review:
                policy = "separate"
            elif mode == "included" and not needs_review and included[pair] <= bills[pair]:
                continue
            elif mode != "pending" and needs_review:
                # A changed signature needs reapproval even after a date move.
                policy = "hold"
            elif (day, card) in card_dates or mode == "included":
                # An alias consumes one whole bill. Only a single unpaired
                # occurrence can cover it, never the sum of smaller bills.
                available = unpaired[pair]
                if not can_decide:
                    match_amount = min(
                        (size for size, count in available.items() if count and size >= amount),
                        default=amount,
                    )
                if mode != "pending" or included[pair] or not available[match_amount]:
                    policy = "hold" if can_decide else "local"
                else:
                    available[match_amount] -= 1
            add(
                "installment",
                row["id"],
                day,
                plan["description"],
                amount,
                card,
                cash,
                policy=policy,
                match_amount=match_amount,
            )

    # Only explicit scenario plans. Generated rule transactions and actual installment
    # purchases/payments are already represented by their source, never a second plan.
    planned_rows = conn.execute(
        f"""
        SELECT t.id,t.scenario_id,s.name,t.description,t.date,t.edit_version,p.account_id,p.amount
        FROM transactions t JOIN scenarios s ON s.id=t.scenario_id JOIN postings p ON p.txn_id=t.id
        WHERE t.scenario_id<>? AND (s.status='active' OR ?) AND t.posted=1 AND t.source_rule_id IS NULL
          AND t.date>s.fork_date AND t.date BETWEEN ? AND ? AND {KRW_TRANSACTION}
        ORDER BY t.id,p.id""",
        (
            ACTUAL_SCENARIO_ID,
            planned_ids is not None,
            start.isoformat(),
            end.isoformat(),
        ),
    )
    if planned_ids is not None:
        ranks = {sid: index for index, sid in enumerate(ancestors)}
        planned_rows = sorted(
            (row for row in planned_rows if row["id"] in planned_ids),
            key=lambda row: ranks.get(row["scenario_id"], len(ranks)),
        )
    plans = {}
    for txn, rows in groupby(planned_rows, lambda row: row["id"]):
        entries = list(rows)
        header = entries[0]
        postings = [(row["account_id"], row["amount"]) for row in entries]
        plans[str(txn)] = header["edit_version"], sorted(postings)
        debits = [account for account, amount in postings if amount > 0]
        credits = (pair for pair in postings if pair[1] < 0)
        key = f"planned/{txn}"
        for leg, (account, amount) in enumerate(credits, 1):
            if consumed_plans is not None and (
                key in consumed_plans or f"{key}/{leg}" in consumed_plans
            ):
                continue
            if account in accounts:
                add(
                    "planned",
                    txn,
                    header["date"],
                    f"{header['name']} · {header['description']}",
                    -amount,
                    debit=debits[0] if len(debits) == 1 else None,
                    credit=account,
                    leg=leg,
                )

    supports_evidence = conn.execute("PRAGMA user_version").fetchone()[0] >= 21
    result = []
    for (*_, policy), kinds in buckets.items():
        # One occurrence of each kind at most. Equal independent purchases survive.
        for group in zip_longest(*kinds.values()):
            options = [item for item in group if item]
            if supports_evidence:
                token, evidence = _candidate_token(
                    policy, options, plans, automatic_splits
                )
            else:
                token, evidence = _token(policy, options), None
            candidate = dict(
                options=options,
                token=token,
                status="pending_duplicate"
                if policy in ("hold", "local") or len(options) > 1
                else "available",
                needs_projection_decision=policy == "hold",
            )
            result.append((candidate, evidence))
    return sorted(result, key=lambda pair: pair[0]["options"][0]["due_date"])


def select_source(conn, command):
    group, evidence = next(
        (
            (group, proof)
            for group, proof in _candidate_groups(conn, command.month)
            if group["token"] == command.token
        ),
        (None, None),
    )
    if group and group["needs_projection_decision"]:
        raise DomainConflictError("할부 관리에서 카드 청구액에 포함할지 먼저 결정하세요")
    options = group["options"] if group else []
    item = next((option for option in options if option["key"] == command.source_key), None)
    if not item:
        raise DomainConflictError("후보가 바뀌었습니다. 목록에서 다시 선택하세요")
    target = conn.execute(
        """INSERT INTO commitments
        (source_kind,source_id,occurrence_date,title,amount,due_date,account_id,
         currency,resolution,version) VALUES(?,?,?,?,?,?,?,'KRW','confirmed',1)""",
        (
            item["kind"],
            item["source_id"],
            item["due_date"],
            item["title"],
            int(item["amount"]),
            item["due_date"],
            item["account_id"],
        ),
    ).lastrowid
    # Delete the live alias with its source so SQLite rowid reuse cannot
    # hide a new rule. The frozen commitment and receipt stay intact.
    for option in options:
        source = int(option["source_id"])
        kind = option["kind"]
        conn.execute(
            """INSERT INTO commitment_sources
               (occurrence_key, rule_id, installment_id, planned_id, to_account_id, commitment_id)
               VALUES(?,?,?,?,?,?)""",
            (
                option["key"],
                source if kind == "recurring_rule" else None,
                source if kind == "installment" else None,
                source if kind == "planned" else None,
                option["to_account_id"],
                target,
            ),
        )
        split_rule = (
            option is item
            and kind == "recurring_rule"
            and option["to_account_id"] is None
        )
        if evidence is not None and (kind == "planned" or split_rule):
            conn.execute(
                "UPDATE commitment_sources SET planned_evidence=? WHERE occurrence_key=? AND commitment_id=?",
                (evidence, option["key"], target),
            )
        conn.executemany(
            "INSERT INTO commitment_card_splits(occurrence_key,card_id,amount) VALUES(?,?,?)",
            [(option["key"], card, int(share)) for card, share in option["split_cards"]],
        )
    return target
