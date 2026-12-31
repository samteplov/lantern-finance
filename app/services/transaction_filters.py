"""The Transactions page filters, shared by the list and the CSV export (UI-33).

Only the filters the user picks: which accounts are visible at all (inactive
accounts, "Show Txns" off) is the caller's business, because the list hides
them and the export keeps them (B-21).
"""
import uuid
from datetime import date

from sqlalchemy import func, or_

from app.models import Category, Transaction

TRANSFER_FILTERS = ("only", "exclude")
AMOUNT_TYPES = ("expenses", "income")


def parse_date(value: str | None) -> date | None:
    if value and value.strip():
        try:
            return date.fromisoformat(value.strip())
        except ValueError:
            return None
    return None


def apply_filters(query, *, category_id=None, search=None, start_date=None, end_date=None,
                  amount_type=None, transfer=None):
    """Narrow a select that joins Category (outer) the way the list's filters do.

    Malformed values are ignored, as the list always has.
    """
    category_id = (category_id or "").strip()
    if category_id == "uncategorized":
        query = query.where(Transaction.category_id.is_(None))
    elif category_id == "investments":
        query = query.where(func.lower(Category.name).in_(["investments", "investment"]))
    elif category_id == "income":
        query = query.where(func.lower(Category.name) == "income")
    elif category_id:
        try:
            query = query.where(Transaction.category_id == uuid.UUID(category_id))
        except ValueError:
            pass

    search = (search or "").strip()
    if search:
        # autoescape: "50%" finds "50%", not "500"; "_" isn't a wildcard either.
        query = query.where(or_(Transaction.description.icontains(search, autoescape=True),
                                Transaction.clean_description.icontains(search, autoescape=True)))

    if start_date:
        query = query.where(Transaction.date >= start_date)
    if end_date:
        query = query.where(Transaction.date <= end_date)

    transfer = (transfer or "").strip()
    if transfer == "only":
        query = query.where(Transaction.is_transfer == True)  # noqa: E712
    elif transfer == "exclude":
        query = query.where(Transaction.is_transfer == False)  # noqa: E712

    amount_type = (amount_type or "").strip()
    if amount_type == "expenses":
        query = query.where(Transaction.amount < 0)
    elif amount_type == "income":
        query = query.where(Transaction.amount > 0)
    return query
