import uuid
from datetime import date, datetime
from enum import Enum as PyEnum
from sqlalchemy import String, Boolean, Date, DateTime, Enum, Integer, Numeric, false
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship
from app.database import Base
from app.timeutils import utcnow


class AccountType(PyEnum):
    CHECKING = "checking"
    SAVINGS = "savings"
    CREDIT_CARD = "credit_card"
    INVESTMENT = "investment"
    LOAN = "loan"
    REAL_ESTATE = "real_estate"
    OTHER = "other"


class AssetClass(PyEnum):
    CASH = "cash"
    STOCKS = "stocks"
    BONDS = "bonds"
    REAL_ESTATE = "real_estate"
    CRYPTO = "crypto"
    COMMODITIES = "commodities"
    MIXED = "mixed"  # For accounts with multiple asset types
    OTHER = "other"
    NOT_APPLICABLE = "not_applicable"  # For liabilities


class Account(Base):
    __tablename__ = "accounts"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    simplefin_id: Mapped[str | None] = mapped_column(String(255), unique=True, nullable=True)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    institution: Mapped[str | None] = mapped_column(String(255), nullable=True)
    account_type: Mapped[AccountType] = mapped_column(
        Enum(AccountType, values_callable=lambda x: [e.value for e in x]),
        default=AccountType.OTHER
    )
    is_asset: Mapped[bool] = mapped_column(Boolean, default=True)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    is_manual: Mapped[bool] = mapped_column(Boolean, default=False)
    show_transactions: Mapped[bool] = mapped_column(Boolean, default=True)
    is_liquid: Mapped[bool] = mapped_column(Boolean, default=True)
    is_retirement: Mapped[bool] = mapped_column(Boolean, default=False)
    # Contributions are deducted from the paycheck before it lands (TSP,
    # 401(k)), so monthly Net doesn't subtract them again. Off: paid from income
    # already counted (IRA from checking, brokerage, HYSA), so Net subtracts them.
    # Migration 030 set it on every account that was marked retirement.
    contributions_from_paycheck: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=false(), nullable=False
    )
    asset_class: Mapped[AssetClass] = mapped_column(
        Enum(AssetClass, values_callable=lambda x: [e.value for e in x]),
        default=AssetClass.OTHER
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime, default=utcnow
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, default=utcnow, onupdate=utcnow
    )
    last_synced_at: Mapped[datetime | None] = mapped_column(
        DateTime, nullable=True
    )
    # The bank's as-of date for the last synced balance (C-16, migration 032).
    last_balance_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    last_sync_error: Mapped[str | None] = mapped_column(
        String(500), nullable=True
    )
    payment_url: Mapped[str | None] = mapped_column(
        String(1000), nullable=True
    )
    payment_due_day: Mapped[int | None] = mapped_column(
        Integer, nullable=True
    )
    statement_close_day: Mapped[int | None] = mapped_column(
        Integer, nullable=True
    )
    fixed_monthly_payment: Mapped[float | None] = mapped_column(
        Numeric(12, 2), nullable=True
    )

    # Relationships
    transactions: Mapped[list["Transaction"]] = relationship(
        "Transaction", back_populates="account", cascade="all, delete-orphan"
    )
    balance_snapshots: Mapped[list["BalanceSnapshot"]] = relationship(
        "BalanceSnapshot", back_populates="account", cascade="all, delete-orphan"
    )
    holdings: Mapped[list["Holding"]] = relationship(
        "Holding", back_populates="account", cascade="all, delete-orphan"
    )

    @property
    def display_type(self) -> str:
        return self.account_type.value.replace("_", " ").title()

    @property
    def display_asset_class(self) -> str:
        return self.asset_class.value.replace("_", " ").title()
