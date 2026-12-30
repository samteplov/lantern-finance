"""Money-flow helpers shared by the calculations (C-4, C-11): signed flows,
floors, and how a liability balance splits. Re-exported by app.services.calculations.
"""
from decimal import Decimal

from sqlalchemy import and_, case, func

from app.models import (
    Account,
    AccountType,
    Category,
    Transaction,
)

# ROADMAP C-4: contributions, employer match and withdrawals count by direction
# on accounts where the money lands (savings and investment accounts): a
# contribution is money in, and money out in a contribution category (a
# reversal) reduces it; a withdrawal is money out, and money in reduces it.
# Other account types keep the old sign-blind abs(), so a contribution recorded
# on, say, an "Other" HSA account isn't reversed. Each (account, month, flow)
# is floored at 0, like spending, so every page that groups these flows by
# account and month agrees. docs/metrics.md has the rule.
DIRECTIONAL_ACCOUNT_TYPES = (AccountType.SAVINGS, AccountType.INVESTMENT)
DIRECTIONAL_ACCOUNT_TYPE_VALUES = frozenset(t.value for t in DIRECTIONAL_ACCOUNT_TYPES)


def flow_amount_expr():
    """SQL: the signed amount a transaction adds to its investment flow."""
    directional = Account.account_type.in_(DIRECTIONAL_ACCOUNT_TYPES)
    return case(
        (and_(directional, Category.investment_flow_type == Category.INVESTMENT_FLOW_WITHDRAWAL),
         -Transaction.amount),
        (directional, Transaction.amount),
        else_=func.abs(Transaction.amount),
    )


def flow_amount(flow_type, account_type, amount) -> Decimal:
    """Python twin of flow_amount_expr, for rows already loaded."""
    amount = amount or Decimal("0")
    account_type = getattr(account_type, "value", account_type)
    if account_type in DIRECTIONAL_ACCOUNT_TYPE_VALUES:
        return -amount if flow_type == Category.INVESTMENT_FLOW_WITHDRAWAL else amount
    return abs(amount)


def owed_and_credit(account, balance) -> tuple[Decimal, Decimal]:
    """(amount owed, credit) for a liability account's balance (C-11).

    Banks report what you owe on a card or loan as a negative balance; a
    positive one on a synced account is a credit (an overpaid card): money the
    bank owes you, an asset, not debt. abs() counted it as debt, so net worth
    was low by twice the credit. Manual accounts keep abs(): their balances
    were entered with either sign.
    """
    balance = balance or Decimal("0")
    if not account.is_manual and balance > 0:
        return Decimal("0"), balance
    return abs(balance), Decimal("0")


def floor0(amount) -> Decimal:
    """One (account, month, flow) total, never below zero (C-4)."""
    return amount if amount and amount > 0 else Decimal("0")


def floored_flow_total(rows) -> Decimal:
    """Total of (unit_key, flow_amount) pairs: each unit is summed, then floored."""
    units: dict = {}
    for key, amount in rows:
        units[key] = units.get(key, Decimal("0")) + amount
    return sum((floor0(v) for v in units.values()), Decimal("0"))
