"""Resolve user-confirmed occurrences within the same read snapshot as the forecast."""

import hashlib
import json
from collections import Counter, defaultdict
from datetime import date

from moneymap.domain.errors import DomainValidationError
from moneymap.domain.payoff import compare

from .cash_month import cash_accounts, cash_projection
from .commitments import links
from .loans import loan_report
from .reporting import SqliteLedgerQueries


def _paid(conn, loan, p, dues):
    paid = Counter()
    allocations = Counter()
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
        if day and p.first_due <= day <= p.through:
            amount = int(entry["allocated_amount"])
            paid[day, entry["kind"]] += amount
            allocations[day, entry["transaction_id"]] += amount
    residual = {}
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
            day not in dues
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
    return residual, allocations, warnings


def _schedules(conn, p, debt, selected):
    return {
        f"commitment/{r['id']}": r
        for r in conn.execute(
            """
    SELECT c.* FROM commitments c
    WHERE c.settlement_date BETWEEN ? AND ? AND
      (c.source_kind='manual' OR (c.source_kind IN ('planned','recurring_rule') AND
       EXISTS (SELECT 1 FROM commitment_sources s WHERE s.commitment_id=c.id
               GROUP BY s.commitment_id HAVING MIN(s.to_account_id)=? AND MAX(s.to_account_id)=?
               AND COUNT(s.to_account_id)=COUNT(*))))""",
            (p.as_of_date, p.through, debt, debt),
        )
        if r["account_id"] in selected
    }


def _linked_payments(conn, p, debt, schedules, events, paid, allocations):
    # A settlement and a contract allocation describe opposite legs of the same
    # transfer. Never infer the paid portion from an amount or date alone.
    debt_transfers = {
        row[0]
        for row in conn.execute(
            """
        SELECT DISTINCT l.transaction_id FROM commitment_allocations l
        JOIN postings p ON p.txn_id=l.transaction_id
        WHERE p.account_id=? AND p.amount>0 AND l.stage='settlement'""",
            (debt,),
        )
    }
    settlements = defaultdict(Counter)
    required = set()
    for link in links(conn):
        key = f"commitment/{link['commitment_id']}"
        if (
            key not in schedules
            or link["stage"] != "settlement"
            or link["allocated_date"] > p.as_of_date
        ):
            continue
        if (
            schedules[key]["source_kind"] == "manual"
            and link["transaction_id"] not in debt_transfers
        ):
            continue
        if link["needs_relink"]:
            raise DomainValidationError(f"{key} 실제 결제를 다시 연결하세요")
        settlements[key][link["transaction_id"]] += link["allocated_amount"]
    pending = {
        event.source_key: -event.confirmed for event in events if event.confirmed
    }
    for key, row in schedules.items():
        stamp = row["settlement_date"]
        if row["source_kind"] == "manual" and key not in settlements:
            continue
        day = date.fromisoformat(stamp)
        amount = pending.get(key, 0)
        if amount == row["amount"]:
            continue
        required.add(key)
        evidence = settlements[key]
        if (
            day not in paid
            or sum(paid[day]) != amount
            or sum(evidence.values()) != row["amount"] - amount
            or any(allocations[stamp, txn] != value for txn, value in evidence.items())
        ):
            raise DomainValidationError(
                f"{stamp} {key} 결제와 계약 명세의 분개 연결을 확인하세요"
            )
    return required


def _candidates(conn, p, loan, dues, events, raw, schedules, required):
    debt = loan["account_id"]
    warnings = []
    options = []
    projections = {}
    for item in raw:
        if item.kind == "installment":
            continue
        key = (
            f"planned/{item.id}"
            if item.kind == "planned_transaction"
            else f"recurring_rule/{item.id}/{item.date}"
        )
        projections[key] = item
    versions = dict(
        conn.execute(
            """SELECT id,edit_version FROM transactions
      WHERE scenario_id<>1 AND date BETWEEN ? AND ?""",
            (p.as_of_date, p.through),
        )
    )
    for event in events:
        key = event.source_key
        amount = -(event.confirmed + event.forecast + event.assumptions)
        if amount <= 0:
            continue
        if key in schedules:
            row = schedules[key]
            title = row["title"]
            if (
                row["source_kind"] == "manual"
                and key not in required
                and (event.date not in dues or row["amount"] != amount)
            ):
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
                else item.postings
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
    loan = next(
        (
            row
            for row in loan_report(conn, p.as_of_date)["loans"]
            if row["id"] == p.loan_id
        ),
        None,
    )
    if not loan or loan["account_grouped"]:
        raise DomainValidationError("말단 부채 계정의 계약을 확인하세요")
    paid, allocations, warnings = _paid(conn, loan, p, dues)
    balances = SqliteLedgerQueries(conn).actual_krw_balances(start)
    close = sum(balances.get(key, 0) for key in selected)
    events, notices, raw = cash_projection(conn, sid, start, end, selected)
    if loan["annual_rate"] is None:
        raise DomainValidationError("기준일부터 적용할 금리 이력이 필요합니다")
    if p.extra > int(loan["closing_principal"]):
        raise DomainValidationError("추가 원금이 잔여 원금보다 큽니다")
    schedules = _schedules(conn, p, loan["account_id"], selected)
    required = _linked_payments(
        conn, p, loan["account_id"], schedules, events, paid, allocations
    )
    options, skipped = _candidates(
        conn, p, loan, dues, events, raw, schedules, required
    )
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
