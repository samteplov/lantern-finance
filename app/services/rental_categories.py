"""Shared rental expense categories, separate from normal transaction categories."""

from sqlalchemy import select
from app.models.property_transaction import RentalExpenseCategory


async def list_rental_categories(db):
    return list(
        (
            await db.scalars(
                select(RentalExpenseCategory).order_by(RentalExpenseCategory.name)
            )
        ).all()
    )
