"""Compare month ends and explain the delta from one request snapshot."""

import calendar
from collections import defaultdict
from datetime import date, timedelta

from moneymap.domain.errors import DomainValidationError
from moneymap.domain.valuation import as_string, full_value

from .valuations import fill_earnings, to_won


def _month_end(month):
    year, number = map(int, month.split("-"))
    return f"{month}-{calendar.monthrange(year, number)[1]}"


def _snapshot(day, accounts, balances, tracked, marks, rates, mismatches):
    assets = liabilities = 0
    missing, rows = [], []
    for key, account in accounts.items():
        if account["type"] not in ("asset", "liability"):
            continue
        currency = account["currency"]
        raw = balances[key]
        manual = key in tracked
        if not raw and not manual and key not in mismatches:
            continue
        mark = marks.get((key, day[:7]))
        rate = rates.get((currency, day))
        book = to_won(raw, currency, rate) if key not in mismatches else None
        value = full_value(mark) if manual else book
        if key in mismatches:
            value = None
        liability = account["type"] == "liability" or (
            account["is_overdraft"] and raw < 0
        )
        if value is None:
            missing.append(key)
        elif liability:
            liabilities -= value
        else:
            assets += value
        rows.append(
            dict(
                account_id=key,
                name=account["name"],
                currency=currency,
                archived=bool(account["archived"]),
                minor=str(raw),
                liability=bool(liability),
                rate=rate,
                book=as_string(book),
                manual=manual,
                include_cash=bool(mark["include_cash"]) if mark else None,
                mismatch=key in mismatches,
                value=as_string(-value if liability and value is not None else value),
            )
        )
    return dict(
        day=day,
        assets=str(assets),
        liabilities=str(liabilities),
        subtotal=str(assets - liabilities),
        net_worth=None if missing else str(assets - liabilities),
        missing=missing,
        accounts=rows,
    )


def compare(conn, start, end):
    if start >= end:
        raise DomainValidationError("비교할 월은 기준월보다 뒤여야 합니다")
    first, last = _month_end(start), _month_end(end)
    accounts = {
        a["id"]: a
        for a in conn.execute("""
        SELECT id, name, currency, type, archived, is_overdraft
        FROM accounts ORDER BY id""")
    }
    tracked = {
        row[0]
        for row in conn.execute(
            "SELECT DISTINCT account_id FROM valuations WHERE month<=?", (end,)
        )
    }
    marks = {
        (r["account_id"], r["month"]): r
        for r in conn.execute(
            "SELECT * FROM valuations WHERE month IN (?,?)", (start, end)
        )
    }
    rates = {
        (row["currency"], row["rate_date"]): row["rate"]
        for row in conn.execute(
            "SELECT * FROM fx_quotes WHERE rate_date BETWEEN ? AND ?", (first, last)
        )
    }

    first_day = date.fromisoformat(first) + timedelta(days=1)
    fills = fill_earnings(conn, first_day.isoformat(), last)
    income_unconfirmed = (
        conn.execute(
            "SELECT 1 FROM valuations WHERE month>? AND month<=? AND NOT income_confirmed LIMIT 1",
            (start, end),
        ).fetchone()
        is not None
    )
    initial, final = defaultdict(int), defaultdict(int)
    flows, earnings, equity = defaultdict(int), defaultdict(int), defaultdict(int)
    invalid_open, invalid_close, unresolved = set(), set(), set()
    for row in conn.execute(
        """
        SELECT t.id, t.date, p.account_id, p.amount, p.currency, f.side, f.principal,
               k.id AS exchange
        FROM postings p JOIN transactions t ON t.id=p.txn_id
        LEFT JOIN fx_trades f ON f.native_txn=t.id
        LEFT JOIN fx_trades k ON k.krw_txn=t.id
        WHERE t.scenario_id=1 AND t.posted=1 AND t.date<=?""",
        (last,),
    ):
        key, day, minor, currency = (
            row["account_id"],
            row["date"],
            row["amount"],
            row["currency"],
        )
        account = accounts[key]
        kind = account["type"]
        mismatch = account["currency"] != currency
        if kind in ("asset", "liability"):
            if mismatch:
                invalid_close.add(key)
                if day <= first:
                    invalid_open.add(key)
            else:
                final[key] += minor
                if day <= first:
                    initial[key] += minor
        if day <= first:
            continue
        if kind == "equity" and (row["side"] or row["exchange"]):
            continue
        if row["side"]:
            # The native leg has a known KRW counterpart; exclude fees,
            # which are already recorded on the expense account.
            won = row["principal"] if row["side"] == "buy" else -row["principal"]
        else:
            won = to_won(minor, currency, rates.get((currency, day)))
        if row["id"] in fills:
            # A mark replaces book value, so only profit affects its flow.
            # Unmarked assets retain the full cash flow: recovered principal
            # belongs in the residual, never in income or exchange gains.
            profit = fills[row["id"]]
            if profit is None:
                unresolved.add(key)
                continue
            if kind in ("income", "expense"):
                won = -profit
            elif key in tracked:
                won = profit
        if mismatch or won is None:
            unresolved.add(key)
        elif kind in ("asset", "liability"):
            flows[key] += won
        elif kind in ("income", "expense"):
            earnings[key] -= won
        elif kind == "equity":
            equity[key] -= won

    opening = _snapshot(first, accounts, initial, tracked, marks, rates, invalid_open)
    closing = _snapshot(last, accounts, final, tracked, marks, rates, invalid_close)

    def item(key, kind, amount):
        return dict(
            account_id=key,
            name=accounts[key]["name"],
            kind=kind,
            amount=as_string(amount),
        )

    net_income = (
        None
        if income_unconfirmed
        or any(accounts[k]["type"] in ("income", "expense") for k in unresolved)
        else sum(earnings.values())
    )
    gain = exchange = delta = other = None
    changes = []
    if not opening["missing"] and not closing["missing"]:
        delta = int(closing["net_worth"]) - int(opening["net_worth"])
        if not unresolved and not income_unconfirmed:
            gain = exchange = 0
            for key, account in accounts.items():
                currency = account["currency"]
                if key in tracked:
                    diff = (
                        full_value(marks[key, end])
                        - full_value(marks[key, start])
                        - flows[key]
                    )
                    gain += diff
                    changes.append(item(key, "valuation", diff))
                elif currency != "KRW" and (initial[key] or final[key] or flows[key]):
                    start_value = to_won(
                        initial[key], currency, rates.get((currency, first))
                    )
                    end_value = to_won(
                        final[key], currency, rates.get((currency, last))
                    )
                    diff = end_value - start_value - flows[key]
                    exchange += diff
                    changes.append(item(key, "exchange", diff))
            other = delta - net_income - gain - exchange
    return dict(
        opening=opening,
        closing=closing,
        change=as_string(delta),
        net_income=as_string(net_income),
        valuation_change=as_string(gain),
        exchange_change=as_string(exchange),
        other=as_string(other),
        changes=changes,
        income_sources=[
            item(k, "income", v)
            for k, v in sorted(earnings.items())
            if k not in unresolved and not income_unconfirmed
        ],
        equity_sources=[
            item(k, "equity", v)
            for k, v in sorted(equity.items())
            if k not in unresolved
        ],
        unresolved=[item(k, "unresolved", None) for k in sorted(unresolved)],
        income_unconfirmed=income_unconfirmed,
        fill_mismatch=any(n is None for n in fills.values()),
    )
