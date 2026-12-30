"""Cash flows are the owner's actual transactions (not ownership-adjusted again)."""

from decimal import Decimal
from datetime import date
from app.timeutils import local_today

EXPENSE_CATEGORIES = (
    "Mortgage payments",
    "Maintenance & repairs",
    "Capital improvements",
    "Property taxes",
    "Insurance",
    "Utilities",
    "Property management",
    "HOA fees",
    "Other",
)
ZERO = Decimal("0")


def is_refund(tx) -> bool:
    """A positive rental row that is money back on an expense (C-21).

    Decided by the transaction's own category: a refund is money in on a
    category counted as a real-estate expense and not as real-estate income.
    Everything else positive stays rental income, as before. The caller must
    load ``tx.category`` (``selectinload(Transaction.category)``).
    """
    category = tx.category
    return (
        tx.amount > 0
        and category is not None
        and bool(category.include_in_real_estate_expense)
        and not category.include_in_real_estate_income
    )


def is_income_reversal(tx) -> bool:
    """A negative rental row that takes rent back (a bounced or refunded rent
    payment): money out on a category counted as real-estate income and not as
    a real-estate expense. It reduces income, as on the Properties top card."""
    category = tx.category
    return (
        tx.amount < 0
        and category is not None
        and bool(category.include_in_real_estate_income)
        and not category.include_in_real_estate_expense
    )


def summarize(rows, year, month=None):
    income = expenses = ZERO
    breakdown = {}
    for row in rows:
        tx = row.transaction
        if (
            tx.is_hidden
            or tx.is_transfer
            or tx.date.year != year
            or (month and tx.date.month != month)
        ):
            continue
        if (tx.amount > 0 and not is_refund(tx)) or is_income_reversal(tx):
            income += tx.amount
        else:
            # A refund (C-21) reduces its expense bucket instead of counting
            # as income; net is unchanged. Not floored: a month whose refund
            # beats its spend shows a negative bucket.
            expenses -= tx.amount
            breakdown[row.expense_category] = (
                breakdown.get(row.expense_category, ZERO) - tx.amount
            )
    return dict(
        income=income, expenses=expenses, net=income - expenses, breakdown=breakdown
    )


def performance(rows, initial, equity, today=None):
    today = today or local_today()
    included = [
        r
        for r in rows
        if not r.transaction.is_hidden
        and not r.transaction.is_transfer
        and r.transaction.date <= today
    ]
    net = sum((r.transaction.amount for r in included), ZERO)
    capex = sum(
        (
            -r.transaction.amount
            for r in included
            # A refunded improvement comes back out of the basis (C-21).
            if r.rental_category.is_capital_improvement
            and (r.transaction.amount < 0 or is_refund(r.transaction))
        ),
        ZERO,
    )
    return performance_from_totals(net, capex, initial, equity)


def performance_from_totals(net, capex, initial, equity):
    """Lifetime return from the recorded net cash flow and capital improvements."""
    total_return = (
        equity - initial + net if equity is not None and initial is not None else None
    )
    basis = initial + capex if initial is not None else None
    roi = (
        total_return / basis * 100
        if total_return is not None and basis and basis > 0
        else None
    )
    return dict(total_return=total_return, roi=roi, net=net, basis=basis)


async def lifetime_totals(db, property_ids, today=None) -> dict:
    """Per property, (net, capex) as performance() adds them up, in SQL
    (PERF-5), so the Properties page needn't load every rental row ever."""
    from sqlalchemy import and_, case, func, or_, select

    from app.models import Category, PropertyTransaction, Transaction
    from app.models.property_transaction import RentalExpenseCategory

    today = today or local_today()
    if not property_ids:
        return {}
    refund = and_(Transaction.amount > 0, Category.id.is_not(None),
                  Category.include_in_real_estate_expense == True,  # noqa: E712
                  Category.include_in_real_estate_income == False)  # noqa: E712
    capex_row = and_(RentalExpenseCategory.is_capital_improvement == True,  # noqa: E712
                     or_(Transaction.amount < 0, refund))
    rows = await db.execute(
        select(PropertyTransaction.property_id,
               func.coalesce(func.sum(Transaction.amount), 0),
               func.coalesce(func.sum(case((capex_row, -Transaction.amount), else_=0)), 0))
        .join(Transaction, PropertyTransaction.transaction_id == Transaction.id)
        .outerjoin(Category, Transaction.category_id == Category.id)
        .outerjoin(RentalExpenseCategory, PropertyTransaction.expense_category == RentalExpenseCategory.name)
        .where(PropertyTransaction.property_id.in_(list(property_ids)),
               Transaction.is_hidden == False, Transaction.is_transfer == False,  # noqa: E712
               Transaction.date <= today)
        .group_by(PropertyTransaction.property_id)
    )
    return {pid: (Decimal(net), Decimal(capex)) for pid, net, capex in rows}
