import uuid
from datetime import datetime, date
from decimal import Decimal
from sqlalchemy import String, Boolean, DateTime, Date, Index, Numeric, ForeignKey, Text, UniqueConstraint, false
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship
from app.database import Base
from app.timeutils import utcnow


class Transaction(Base):
    __tablename__ = "transactions"
    __table_args__ = (
        UniqueConstraint("account_id", "simplefin_id", name="uq_transaction_account_simplefin"),
        # Migration 029 (PERF-4). Listed here so SQLite test databases have them too.
        Index("ix_transactions_category_id", "category_id"),
        Index("ix_transactions_account_id_date", "account_id", "date"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    account_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("accounts.id"), nullable=False
    )
    simplefin_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    date: Mapped[date] = mapped_column(Date, nullable=False)
    amount: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    description: Mapped[str] = mapped_column(String(500), nullable=False)
    clean_description: Mapped[str | None] = mapped_column(String(500), nullable=True)
    # The user's own note (UI-16); sync never writes it.
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    category_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("categories.id"), nullable=True
    )
    is_transfer: Mapped[bool] = mapped_column(Boolean, default=False)
    is_hidden: Mapped[bool] = mapped_column(Boolean, default=False)
    # True only when the categorizer (not a human) set the current category_id -
    # controls whether a rule re-run is allowed to touch this transaction.
    auto_categorized: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    # True when the user chose the current category by hand, including clearing it
    # to Uncategorized. Rule re-runs never touch a locked transaction; "Reset to
    # Auto" clears the lock. (auto_categorized alone can't tell "the user cleared
    # it" from "no rule matched at import": both are category NULL, auto False.)
    category_locked: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=false()
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime, default=utcnow
    )

    # Relationships
    account: Mapped["Account"] = relationship("Account", back_populates="transactions")
    category: Mapped["Category | None"] = relationship("Category", back_populates="transactions")

    @property
    def is_expense(self) -> bool:
        return self.amount < 0

    @property
    def is_income(self) -> bool:
        return self.amount > 0

    @property
    def display_description(self) -> str:
        return self.clean_description or self.description
