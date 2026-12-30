import uuid
from datetime import datetime, date
from decimal import Decimal
from sqlalchemy import String, DateTime, Date, Numeric, ForeignKey, UniqueConstraint
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship
from app.database import Base
from app.timeutils import utcnow


class Holding(Base):
    __tablename__ = "holdings"
    HOLDING_CLASS_UNCATEGORIZED = "uncategorized"
    HOLDING_CLASS_LARGE_CAP = "large_cap"
    HOLDING_CLASS_MID_CAP = "mid_cap"
    HOLDING_CLASS_SMALL_CAP = "small_cap"
    HOLDING_CLASS_INTERNATIONAL = "international"
    HOLDING_CLASS_BOND = "bond"
    HOLDING_CLASS_CASH = "cash"
    HOLDING_CLASS_REIT = "reit"
    HOLDING_CLASS_CRYPTO = "crypto"
    HOLDING_CLASS_OTHER = "other"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    account_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("accounts.id"), nullable=False
    )
    ticker: Mapped[str] = mapped_column(String(20), nullable=False)
    price_source: Mapped[str] = mapped_column(String(20), nullable=False, default="yfinance")
    holding_class: Mapped[str] = mapped_column(
        String(40), nullable=False, default=HOLDING_CLASS_UNCATEGORIZED
    )
    name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    shares: Mapped[Decimal] = mapped_column(Numeric(14, 6), nullable=False)
    cost_basis: Mapped[Decimal | None] = mapped_column(Numeric(14, 2), nullable=True)
    cost_basis_per_share: Mapped[Decimal | None] = mapped_column(Numeric(14, 4), nullable=True)

    # Cached price data
    last_price: Mapped[Decimal | None] = mapped_column(Numeric(14, 4), nullable=True)
    last_price_updated: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)

    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, default=utcnow, onupdate=utcnow
    )

    # Relationships
    account: Mapped["Account"] = relationship("Account", back_populates="holdings")

    @property
    def market_value(self) -> Decimal | None:
        """Calculate current market value."""
        if self.last_price is None:
            return None
        return self.shares * self.last_price

    @property
    def gain_loss(self) -> Decimal | None:
        """Calculate unrealized gain/loss."""
        if self.market_value is None or self.cost_basis is None:
            return None
        return self.market_value - self.cost_basis

    @property
    def gain_loss_percent(self) -> Decimal | None:
        """Calculate gain/loss percentage."""
        if self.gain_loss is None or self.cost_basis is None or self.cost_basis == 0:
            return None
        return (self.gain_loss / self.cost_basis) * 100


class TspFundPrice(Base):
    __tablename__ = "tsp_fund_prices"
    __table_args__ = (
        UniqueConstraint("date", "fund_code", name="uq_tsp_fund_date"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    date: Mapped[date] = mapped_column(Date, nullable=False)
    fund_code: Mapped[str] = mapped_column(String(20), nullable=False)
    price: Mapped[Decimal] = mapped_column(Numeric(14, 6), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
