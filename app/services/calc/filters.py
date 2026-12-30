"""The shared transaction and category conditions behind Income and Spending
(ROADMAP ENG-9, the structural fix for C-1 to C-3, where pages had drifted
apart by spelling these out differently). docs/metrics.md defines them.

They produce exactly the SQL the queries used to spell out by hand.
"""
from sqlalchemy import and_

from app.models import Category, Transaction


def counted_transaction():
    """A transaction that counts in totals: not a transfer, not hidden."""
    return and_(Transaction.is_transfer == False, Transaction.is_hidden == False)  # noqa: E712


def spending_category(rental: bool | None = None):
    """A spending category; `rental` True/False keeps only, or leaves out,
    rental-property expense categories (None: either)."""
    condition = Category.include_in_spending == True  # noqa: E712
    if rental is None:
        return condition
    return and_(condition, Category.include_in_real_estate_expense == rental)


def income_category(rental: bool | None = None):
    """An income category (one also marked spending is spending, C-1);
    `rental` as for spending_category, on the rental-income flag."""
    condition = and_(Category.include_in_income == True, Category.include_in_spending == False)  # noqa: E712
    if rental is None:
        return condition
    return and_(condition, Category.include_in_real_estate_income == rental)
