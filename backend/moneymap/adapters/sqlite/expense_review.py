import json
from collections import Counter, defaultdict
from hashlib import sha256

from moneymap.domain.errors import DomainConflictError, DomainValidationError
from moneymap.domain.expense_review import Distribute, distribution, summarize

from .allocations import REPORTABLE
from .commitments import confirmed_schedules, links
from .common import _account_write


def _entries(conn):
    rows = conn.execute(f"""SELECT p.id posting_id,t.id transaction_id,t.edit_version transaction_version,
        t.date,t.description,p.amount,a.id account_id,a.name account,l.id category_id,l.name category,
        r.state,r.reason,r.refund_posting_id,r.refund_version,r.transaction_version saved_version,
        coalesce(r.version,0) version
        FROM transactions t JOIN postings p ON p.txn_id=t.id JOIN accounts a ON a.id=p.account_id
        LEFT JOIN posting_living_categories c ON c.posting_id=p.id
        LEFT JOIN living_categories l ON l.id=c.category_id
        LEFT JOIN expense_review r ON r.posting_id=p.id
        WHERE {REPORTABLE} AND a.type='expense' AND typeof(p.amount)='integer'
        ORDER BY t.date DESC,p.id""")
    entries = {}
    for item in rows:
        row = dict(item)
        saved = row.pop("saved_version")
        row["recheck"] = bool(saved and saved != row["transaction_version"])
        if not saved or row["recheck"]:
            row.update(
                state="unknown", reason="", refund_posting_id=None, refund_version=None
            )
        entries[row["posting_id"]] = row
    for row in entries.values():
        if row["refund_posting_id"]:
            source = entries.get(row["refund_posting_id"])
            if (
                not source
                or source["transaction_version"] != row["refund_version"]
                or source["recheck"]
            ):
                row.update(state="unknown", recheck=True)
            else:
                row["state"] = source["state"]
    return entries


def _classify(conn, change, version):
    entries = _entries(conn)
    row = entries.get(change.posting_id)
    if (
        not row
        or row["transaction_version"] != change.transaction_version
        or version != row["version"]
    ):
        raise DomainConflictError("원거래 또는 판정이 바뀌었습니다. 다시 조회하세요")
    ref = change.refund_for
    if row["amount"] < 0 and change.state != "unknown":
        raise DomainValidationError("환불은 연결한 원거래의 판정을 따릅니다")
    if ref:
        source = entries.get(ref.posting_id)
        if (
            not source
            or source["transaction_version"] != ref.transaction_version
            or source["amount"] <= 0
            or row["amount"] >= 0
            or source["date"] > row["date"]
            or source["recheck"]
        ):
            raise DomainConflictError("원거래의 비용 분개를 다시 선택하세요")
        refunded = sum(
            -r["amount"]
            for r in entries.values()
            if r["refund_posting_id"] == ref.posting_id
            and r["refund_version"] == ref.transaction_version
            and r["posting_id"] != change.posting_id
        )
        if refunded - row["amount"] > source["amount"]:
            raise DomainConflictError("누적 환불액이 원래 비용보다 큽니다")
    conn.execute(
        """INSERT INTO expense_review VALUES(?,?,?,?,?,?,?)
        ON CONFLICT(posting_id) DO UPDATE SET transaction_version=excluded.transaction_version,state=excluded.state,
        reason=excluded.reason,refund_posting_id=excluded.refund_posting_id,refund_version=excluded.refund_version,version=excluded.version""",
        (
            change.posting_id,
            change.transaction_version,
            change.state,
            change.reason,
            ref.posting_id if ref else None,
            ref.transaction_version if ref else None,
            version + 1,
        ),
    )


def save(conn, cmd):
    key = str(cmd.request_id)
    digest = sha256(cmd.model_dump_json().encode()).hexdigest()
    with _account_write(conn):
        receipt = conn.execute(
            "SELECT * FROM expense_review_requests WHERE request_id=?", (key,)
        ).fetchone()
        if receipt:
            if receipt["digest"] != digest:
                raise DomainConflictError("다른 저장에 사용한 요청 번호입니다")
            return dict(version=receipt["version"])
        if isinstance(cmd.change, Distribute):
            _distribute(conn, cmd.change, cmd.version)
        else:
            _classify(conn, cmd.change, cmd.version)
        conn.execute(
            "INSERT INTO expense_review_requests VALUES(?,?,?)",
            (key, digest, cmd.version + 1),
        )
        return dict(version=cmd.version + 1)


def _settlements(conn, entries):
    """Only explicit, still-live links connect an expense to a withdrawal."""
    saved = {
        r["settlement_id"]: r
        for r in conn.execute("SELECT * FROM expense_distributions")
    }
    for schedule in confirmed_schedules(conn):
        live = [r for r in schedule["allocations"] if not r["needs_relink"]]
        payments = [r for r in schedule["allocations"] if r["stage"] == "payment"]
        assigned = Counter()
        for payment in payments:
            if payment["needs_relink"]:
                continue
            assigned[payment["transaction_id"]] += int(payment["allocated_amount"])
        for link in live:
            if link["stage"] != "settlement":
                continue
            # Another partial withdrawal does not invalidate earlier assignments.
            token = sha256(
                json.dumps([link, payments], sort_keys=True).encode()
            ).hexdigest()
            record = saved.get(link["id"])
            valid = record and record["token"] == token
            shares = (
                {int(k): int(v) for k, v in json.loads(record["shares"]).items()}
                if valid
                else {}
            )
            # FX migration can remove a purchase from reportable expenses
            # without changing the transaction version or its allocation.
            if any(
                pid not in entries
                or entries[pid]["transaction_id"] not in assigned
                or amount > int(entries[pid]["amount"])
                for pid, amount in shares.items()
            ):
                valid = False
                shares = {}
            yield dict(
                id=link["id"],
                date=link["allocated_date"],
                amount=link["allocated_amount"],
                transaction_id=link["transaction_id"],
                schedule_id=schedule["id"],
                title=schedule["title"],
                version=record["version"] if record else 0,
                token=token,
                shares=shares,
                assigned=assigned,
                recheck=bool(record and not valid),
            )


def _distribute(conn, change, version):
    entries = _entries(conn)
    items = list(_settlements(conn, entries))
    selected = next((r for r in items if r["id"] == change.settlement_id), None)
    if (
        not selected
        or change.token != selected["token"]
        or selected["version"] != version
    ):
        raise DomainConflictError("결제 연결 또는 배분 정보가 바뀌었습니다")
    capacity = selected["assigned"].copy()
    remaining = defaultdict(dict)
    used = Counter()
    for item in items:
        if item is selected:
            continue
        used.update(item["shares"])
        if item["schedule_id"] == selected["schedule_id"]:
            for pid, value in item["shares"].items():
                capacity[entries[pid]["transaction_id"]] -= value
    for pid, entry in entries.items():
        txn = entry["transaction_id"]
        if txn in capacity and entry["amount"] > used[pid]:
            remaining[txn][pid] = entry["amount"] - used[pid]
    result = distribution(change, int(selected["amount"]), capacity, remaining)
    conn.execute(
        """INSERT INTO expense_distributions VALUES(?,?,?,?)
        ON CONFLICT(settlement_id) DO UPDATE SET token=excluded.token,version=excluded.version,shares=excluded.shares""",
        (selected["id"], change.token, version + 1, json.dumps(result)),
    )


def _unlinked(conn, start, end):
    # Asset outflows on liability payments are evidence to inspect, not
    # automatically assigned consumption (a payment could also repay a loan).
    consumed = Counter()
    for row in links(conn, " WHERE l.stage='settlement'"):
        if not row["needs_relink"]:
            consumed[row["live_posting_id"]] += row["allocated_amount"]
    rows = conn.execute(
        f"""SELECT t.id transaction_id,t.description,t.date,p.id posting_id,p.amount,a.name account
        FROM transactions t JOIN postings p ON p.txn_id=t.id JOIN accounts a ON a.id=p.account_id
        WHERE {REPORTABLE} AND t.date BETWEEN ? AND ? AND p.amount<0 AND a.type='asset'
        AND EXISTS (SELECT 1 FROM postings q JOIN accounts x ON x.id=q.account_id
          WHERE q.txn_id=t.id AND x.type='liability' AND q.amount>0)
        ORDER BY t.date DESC,p.id""",
        (start, end),
    )
    return [
        dict(dict(row), amount=str(-row["amount"] - consumed[row["posting_id"]]))
        for row in rows
        if -row["amount"] > consumed[row["posting_id"]]
    ]


def report(conn, start, end, basis, groups):
    if start > end:
        raise DomainValidationError("조회 기간을 확인하세요")
    entries = _entries(conn)
    methods = defaultdict(list)
    for row in conn.execute(f"""SELECT p.txn_id,p.amount,a.name FROM transactions t JOIN postings p ON p.txn_id=t.id
        JOIN accounts a ON a.id=p.account_id WHERE {REPORTABLE} AND a.type IN ('asset','liability')
        ORDER BY p.id"""):
        methods[row["txn_id"], row["amount"] < 0].append(row["name"])
    choices = {}
    rows = []
    selected = set()
    by_txn = defaultdict(list)
    purchases = []
    for pid, row in entries.items():
        account = f"account:{row['account_id']}"
        category = "category:" + str(row["category_id"] or 0)
        choices[account] = "계정 · " + row["account"]
        choices[category] = "생활 · " + (row["category"] or "미분류")
        row.update(
            methods=methods[row["transaction_id"], row["amount"] > 0],
            amount=str(row["amount"]),
        )
        if int(row["amount"]) > 0:
            by_txn[row["transaction_id"]].append(row)
            if row["date"] <= end and not row["recheck"]:
                purchases.append(row)
        if groups and not groups.intersection((account, category)):
            continue
        selected.add(pid)
        if basis == "transaction" and start <= row["date"] <= end:
            rows.append(row)
    settlements = []
    unassigned = 0
    applied = Counter()
    for item in _settlements(conn, entries):
        amounts = item.pop("shares")
        txns = item.pop("assigned")
        applied.update(amounts)
        if basis != "settlement" or not start <= item["date"] <= end:
            continue
        targets = [r for t in txns for r in by_txn[t]]
        if groups and not any(r["posting_id"] in selected for r in targets):
            continue
        for pid, amount in sorted(amounts.items()):
            if pid in selected:
                rows.append(
                    dict(
                        entries[pid],
                        amount=str(amount),
                        settled_on=item["date"],
                        settlement_transaction=item["transaction_id"],
                    )
                )
        pending = int(item["amount"]) - sum(amounts.values())
        unassigned += pending
        settlements.append(
            dict(
                item,
                unassigned=str(pending),
                targets=[
                    dict(r, allocated=str(amounts.get(r["posting_id"], 0)))
                    for r in targets
                ],
            )
        )
    for row in rows:
        pid = row["posting_id"]
        if basis == "transaction":
            row["unsettled"] = str(max(0, int(row["amount"]) - applied[pid]))
    return dict(
        **summarize(rows),
        rows=rows,
        groups=choices,
        settlements=settlements,
        unlinked=_unlinked(conn, start, end) if basis == "settlement" else [],
        unassigned=str(unassigned),
        purchases=purchases if any(int(r["amount"]) < 0 for r in rows) else [],
    )
