from collections.abc import Iterable
from dataclasses import dataclass

from .account import Account, AccountType
from .money import DEFAULT_CURRENCY

HINT_LIMIT = 5


@dataclass(frozen=True)
class ExpenseHint:
    account_id: int
    category_id: int | None


@dataclass(frozen=True)
class EntryHints:
    payments: list[int]
    expenses: list[ExpenseHint]


def recent_hints(
    accounts: list[Account], postings: Iterable[tuple[int, int | None]]
) -> EntryHints:
    """Keep the first occurrence of each usable choice in newest-first postings."""
    parents = {account.parent_id for account in accounts}
    available = {
        account.id: account.type
        for account in accounts
        if not account.archived
        and not account.is_placeholder
        and not account.is_system
        and account.id not in parents
        and account.currency == DEFAULT_CURRENCY
    }
    payments = []
    expenses = []
    for account_id, category_id in postings:
        kind = available.get(account_id)
        if kind == AccountType.EXPENSE and len(expenses) < HINT_LIMIT:
            hint = ExpenseHint(account_id, category_id)
            if hint not in expenses:
                expenses.append(hint)
        elif (
            kind in (AccountType.ASSET, AccountType.LIABILITY)
            and len(payments) < HINT_LIMIT
            and account_id not in payments
        ):
            payments.append(account_id)
        if len(payments) == len(expenses) == HINT_LIMIT:
            break
    return EntryHints(payments, expenses)
