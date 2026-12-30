"""Real-estate-only details; ordinary transaction categories stay unchanged."""

import uuid
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from app.models.transaction import Transaction
from sqlalchemy import ForeignKey, String, LargeBinary, Boolean
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship
from app.database import Base


class RentalExpenseCategory(Base):
    __tablename__ = "rental_expense_categories"
    name: Mapped[str] = mapped_column(String(100), primary_key=True)
    normalized_name: Mapped[str] = mapped_column(String(100), unique=True)
    is_capital_improvement: Mapped[bool] = mapped_column(Boolean, default=False)


class PropertyTransaction(Base):
    __tablename__ = "property_transactions"
    transaction_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("transactions.id", ondelete="CASCADE"),
        primary_key=True,
    )
    property_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("properties.id", ondelete="CASCADE"), index=True
    )
    expense_category: Mapped[str] = mapped_column(
        String(100), ForeignKey("rental_expense_categories.name"), default="Other"
    )
    rental_category: Mapped["RentalExpenseCategory"] = relationship(lazy="joined")
    transaction: Mapped["Transaction"] = relationship("Transaction")
    receipts: Mapped[list["PropertyReceipt"]] = relationship(
        cascade="all, delete-orphan", passive_deletes=True
    )


class PropertyReceipt(Base):
    __tablename__ = "property_receipts"
    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    transaction_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("property_transactions.transaction_id", ondelete="CASCADE"),
        index=True,
    )
    filename: Mapped[str] = mapped_column(String(255))
    content: Mapped[bytes] = mapped_column(LargeBinary, deferred=True)
