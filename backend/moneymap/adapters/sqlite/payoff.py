"""Resolve user-confirmed occurrences within the same read snapshot as the forecast."""

import hashlib
import json
from collections import Counter, defaultdict
from datetime import date

from moneymap.domain.cash_month import projection_key
from moneymap.domain.errors import DomainValidationError
from moneymap.domain.payoff import compare

from .cash_month import cash_accounts, cash_snapshot
from .commitments import links
from .loans import loan_report
from .reporting import SqliteLedgerQueries
from .rules import rule_edit_token


def _paid(conn, loan, p):
    paid = Counter()
    warnings = []
    for entry in loan["allocations"]:
        if entry["posting_date"] > p.as_of_date:
            continue
        if entry["needs_relink"]:
            raise DomainValidationError("계약의 실제 분개를 다시 연결하세요")
        if entry["kind"] not in ("interest", "regular_principal"):
            continue
        day = entry["statement_date"]
        if not day and entry["posting_date"] == p.as_of_date:
            if p.first_due == p.as_of_date:
                raise DomainValidationError("오늘 납부한 원금·이자를 명세에 연결하세요")
            warnings.append(
                "기준일에 명세 없이 납부한 금액이 있습니다. 첫 납부일은 다음 미납 회차로 지정하세요."
            )
        # Future statement reservations already paid by the close must not
        # disappear when the display window ends before the statement does.
        if day and p.first_due <= day:
            amount = int(entry["allocated_amount"])
            paid[day, entry["kind"]] += amount
    residual = {}
    schedule = p.schedule()
    stamps = {stamp for stamp, _ in paid}
    if p.as_of_date == p.first_due:
        stamps.add(p.first_due)
    for stamp in sorted(stamps):
        day = date.fromisoformat(stamp)
        statement = conn.execute(
            "SELECT principal,interest FROM loan_statements WHERE loan_id=? AND statement_date=?",
            (loan["id"], stamp),
        ).fetchone()
        if (
            not any(schedule.occurrences(day, day))
            or not statement
            or None in statement
            or statement["principal"] != p.regular
        ):
            raise DomainValidationError(
                f"{stamp} 당일 또는 선납 회차의 명세 원금·이자와 일정을 확인하세요"
            )
        principal = statement["principal"] - paid[stamp, "regular_principal"]
        interest = statement["interest"] - paid[stamp, "interest"]
        if min(principal, interest) < 0:
            raise DomainValidationError(f"{stamp} 명세보다 납부액이 큽니다")
        residual[day] = (principal, interest)
    return residual, warnings


def _schedules(conn, p, debt, dues, splits):
    schedules = {}
    for row in conn.execute(
        """
        SELECT c.*, EXISTS (
            SELECT 1 FROM commitment_sources s WHERE s.commitment_id=c.id
            GROUP BY s.commitment_id HAVING MIN(s.to_account_id)=? AND MAX(s.to_account_id)=?
                AND COUNT(s.to_account_id)=COUNT(*)
        ) AS debt_only FROM commitments c
        WHERE c.settlement_date BETWEEN ? AND ?
        AND c.source_kind IN ('manual','planned','recurring_rule')""",
        (debt, debt, p.as_of_date, p.through),
    ):
        if row["account_id"] not in p.account_ids:
            continue
        key = f"commitment/{row['id']}"
        # A verified alias can have several recipients. Even a partial settlement
        # held back from the cash table still needs an unambiguous destination.
        recipients = splits.get(row["id"], ())
        day = date.fromisoformat(row["settlement_date"])
        if day in dues and any(account == debt for account, _ in recipients):
            raise DomainValidationError(
                f"{day} {key} 복합 분개에서 대출 이자와 다른 지출을 구분할 수 없습니다"
            )
        if row["source_kind"] == "manual" or row["debt_only"]:
            schedules[key] = row
    return schedules


def _payment_owners(loans, as_of):
    """Loan allocations validate the live posting, transaction version and account type."""
    owners = defaultdict(Counter)
    for loan in loans.values():
        for entry in loan["allocations"]:
            if entry["posting_date"] > as_of or entry["needs_relink"]:
                continue
            if entry["kind"] in ("interest", "regular_principal"):
                owners[entry["transaction_id"]][
                    loan["id"], entry["statement_date"]
                ] += int(entry["allocated_amount"])
    return owners


def _settlement_postings(conn, debt):
    transfers = set()
    funding = defaultdict(list)
    for txn, account, amount in conn.execute("""
        SELECT txn_id, account_id, amount FROM postings WHERE txn_id IN
        (SELECT transaction_id FROM commitment_allocations WHERE stage='settlement'
         UNION SELECT transaction_id FROM allocation_occurrences)"""):
        if amount > 0 and account == debt:
            transfers.add(txn)
        elif amount < 0:
            funding[txn].append(account)
    return transfers, funding


def _linked_payments(conn, p, loans, schedules, cash, paid):
    # Cash credits identify the outflow, loan allocations its opposite legs.
    if not schedules:
        return {}, set()
    owners = _payment_owners(loans, p.as_of_date)
    transfers, funding = _settlement_postings(conn, loans[p.loan_id]["account_id"])
    stale = defaultdict(set)
    for link in links(
        conn, " WHERE l.stage='settlement' AND l.allocated_date<=?", (p.as_of_date,)
    ):
        if link["needs_relink"]:
            stale[f"commitment/{link['commitment_id']}"].add(link["transaction_id"])
    settlements = defaultdict(list)
    claims = Counter()
    for (schedule, txn, account), value in cash.credits.items():
        if value:
            settlements[f"commitment/{schedule}"].append((txn, account, value))
            claims[txn] += 1
    unmatched = {
        stamp
        for txn, entries in owners.items()
        if not claims[txn]
        for contract, stamp in entries
        if contract == p.loan_id
    }
    pending = {
        event.source_key: -event.confirmed for event in cash.events if event.confirmed
    }
    required = set()
    candidates = {}
    for key, row in schedules.items():
        stamp = row["settlement_date"]
        day = date.fromisoformat(stamp)
        evidence = settlements[key]
        transactions = stale[key] | {txn for txn, _, _ in evidence}
        if (
            row["source_kind"] == "manual"
            and transactions
            and stamp not in unmatched
            and not any(txn in owners or txn in transfers for txn in transactions)
        ):
            continue
        if stale[key]:
            raise DomainValidationError(f"{key} 실제 결제를 다시 연결하세요")
        amount = pending.get(key, 0)
        if amount == row["amount"] and not evidence:
            candidates[key] = row
            continue
        error = f"{stamp} {key} 결제와 계약 명세의 분개 연결을 확인하세요"
        contracts = set()
        for txn, account, value in evidence:
            allocation = owners[txn]
            if (
                len(allocation) != 1
                or claims[txn] != 1
                or account != row["account_id"]
                or funding[txn] != [account]
            ):
                raise DomainValidationError(error)
            (contract, statement), allocated = next(iter(allocation.items()))
            if statement != stamp or allocated != value:
                raise DomainValidationError(error)
            contracts.add(contract)
        if (
            len(contracts) != 1
            or sum(value for _, _, value in evidence) != row["amount"] - amount
        ):
            raise DomainValidationError(error)
        if p.loan_id not in contracts:
            # Another contract owns the payment. Keep its residual cash event.
            continue
        if day not in paid or sum(paid[day]) != amount:
            raise DomainValidationError(error)
        candidates[key] = row
        required.add(key)
    return candidates, required


def _rule_versions(inputs):
    # A numeric rule id and even the entire payload may be reused after deletion.
    revisions = dict(inputs.ancestor_versions)
    revisions[inputs.scenario.id] = inputs.scenario.version
    revisions[1] = inputs.actual_rule_revision
    return {
        rule.id: (rule.scenario_id, revisions[rule.scenario_id], rule_edit_token(rule))
        for rule in (*inputs.actual_rules, *inputs.owned_rules)
    }


def _candidates(conn, p, loan, dues, cash, schedules, required):
    rules = _rule_versions(cash.inputs)
    debt = loan["account_id"]
    warnings = []
    options = []
    projections = {
        projection_key(item): item for item in cash.raw if item.kind != "installment"
    }
    versions = dict(
        conn.execute(
            """SELECT id,edit_version FROM transactions
      WHERE scenario_id<>1 AND date BETWEEN ? AND ?""",
            (p.as_of_date, p.through),
        )
    )
    for event in cash.events:
        key = event.source_key
        amount = -(event.confirmed + event.forecast + event.assumptions)
        if amount <= 0:
            continue
        if key in schedules:
            row = schedules[key]
            title = row["title"]
            if row["source_kind"] == "manual" and event.date not in dues:
                continue
            safe = True
            version = row["version"]
        elif key in projections:
            item = projections[key]
            if not any(
                account == debt and value > 0 for account, value in item.postings
            ):
                continue
            title = item.label
            safe = len(item.postings) == 2 and (debt, amount) in item.postings
            version = (
                versions[item.id]
                if item.kind == "planned_transaction"
                else (item.origin, rules[item.id])
            )
        else:
            continue
        if event.date not in dues:
            warnings.append(
                f"{event.date} {title} ({key})은 정기 납부일과 달라 별도 지출로 반영했습니다."
            )
            continue
        if not safe:
            raise DomainValidationError(
                f"{event.date} {title} ({key})의 납부일·부분 결제·분개 연결을 확인하세요"
            )
        options.append(
            dict(
                date=event.date.isoformat(),
                source_key=key,
                title=title,
                amount=str(amount),
                version=version,
                required=key in required,
            )
        )
    return options, warnings


def payoff_preview(conn, sid, p):
    dues = p.due_dates()
    start, end = map(date.fromisoformat, (p.as_of_date, p.through))
    selected = set(p.account_ids)
    cash_accounts(conn, selected)
    loans = {row["id"]: row for row in loan_report(conn, p.as_of_date)["loans"]}
    loan = loans.get(p.loan_id)
    if not loan or loan["account_grouped"]:
        raise DomainValidationError("말단 부채 계정의 계약을 확인하세요")
    paid, warnings = _paid(conn, loan, p)
    balances = SqliteLedgerQueries(conn).actual_krw_balances(start)
    close = sum(balances.get(key, 0) for key in selected)
    cash = cash_snapshot(conn, sid, start, end, selected)
    events, notices = cash.events, cash.notices
    if loan["annual_rate"] is None:
        raise DomainValidationError("기준일부터 적용할 금리 이력이 필요합니다")
    if p.extra > int(loan["closing_principal"]):
        raise DomainValidationError("추가 원금이 잔여 원금보다 큽니다")
    schedules = _schedules(conn, p, loan["account_id"], dues, cash.sources.splits)
    schedules, required = _linked_payments(conn, p, loans, schedules, cash, paid)
    options, skipped = _candidates(conn, p, loan, dues, cash, schedules, required)
    warnings.extend(skipped)
    inputs = dict(p.model_dump(), extra=str(p.extra), regular=str(p.regular))
    identity = dict(scenario_id=sid, inputs=inputs)
    context = [
        sid,
        loan["id"],
        loan["version"],
        sorted(selected),
        options,
        p.as_of_date,
        p.first_due,
        p.through,
    ]
    token = hashlib.sha256(json.dumps(context).encode()).hexdigest()
    if options and p.review is None and not p.replace:
        return dict(candidates=options, token=token, **identity)
    replaced = {
        row["date"]: row["source_key"]
        for row in options
        if row["source_key"] in p.replace
    }
    stale = (options or p.review is not None) and p.review != token
    if stale or len(replaced) != len(p.replace):
        raise DomainValidationError(
            "회차 출처를 다시 확인하세요. 납부일마다 한 건만 선택하세요"
        )
    if any(row["required"] and row["source_key"] not in p.replace for row in options):
        raise DomainValidationError("이미 연결한 부분 결제의 미납분을 선택하세요")
    retained = [event for event in events if event.source_key not in p.replace]
    result = compare(p, loan, close, retained, dues, paid, replaced)
    warnings.extend(notices["warnings"])
    for name in ("overdue_unsettled", "unscheduled_settlement", "unassigned"):
        warnings.extend(
            f"{row['title']} {row['amount']}원 미반영 · 월간 현금표에서 확인하세요"
            for row in notices[name]
        )
    if paid:
        warnings.append("당일·선납 회차는 명세의 미납 원금과 이자만 반영했습니다.")
    return dict(
        result,
        warnings=warnings,
        opening_principal=loan["closing_principal"],
        rates=[
            dict(effective_date=p.as_of_date, annual_rate=loan["annual_rate"]),
            *(
                rate
                for rate in loan["rates"]
                if p.as_of_date < rate["effective_date"] <= p.through
            ),
        ],
        **identity,
    )
