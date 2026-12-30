import uuid
from datetime import datetime, date
from decimal import Decimal
from sqlalchemy import String, DateTime, Date, Numeric, ForeignKey, Text
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship
from app.database import Base
from app.timeutils import utcnow


class Property(Base):
    __tablename__ = "properties"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    address: Mapped[str] = mapped_column(String(500), nullable=False)
    city: Mapped[str] = mapped_column(String(100), nullable=False)
    state: Mapped[str] = mapped_column(String(50), nullable=False)
    zip_code: Mapped[str] = mapped_column(String(20), nullable=False)

    purchase_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    purchase_price: Mapped[Decimal | None] = mapped_column(Numeric(14, 2), nullable=True)

    initial_cash_invested: Mapped[Decimal | None] = mapped_column(Numeric(14, 2), nullable=True)

    current_value: Mapped[Decimal | None] = mapped_column(Numeric(14, 2), nullable=True)
    value_last_updated: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)

    # Ownership percentage (for partial ownership, e.g., 50% = 50)
    ownership_percent: Mapped[Decimal] = mapped_column(Numeric(5, 2), default=Decimal("100.00"))

    # Zillow integration
    zillow_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    zillow_zpid: Mapped[str | None] = mapped_column(String(50), nullable=True)

    # Link to loan account
    loan_account_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("accounts.id"), nullable=True
    )

    is_active: Mapped[bool] = mapped_column(default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, default=utcnow, onupdate=utcnow
    )

    # Relationships
    loan_account: Mapped["Account | None"] = relationship("Account", foreign_keys=[loan_account_id])
    value_history: Mapped[list["PropertyValueHistory"]] = relationship(
        "PropertyValueHistory", back_populates="property", cascade="all, delete-orphan"
    )

    @property
    def equity(self) -> Decimal | None:
        """Calculate equity = current value - loan balance."""
        if self.current_value is None:
            return None
        if self.loan_account is None:
            return self.current_value
        # Get latest loan balance (will be negative for liabilities)
        from sqlalchemy import select, func
        # This will be calculated in the service layer
        return None

    @property
    def full_address(self) -> str:
        return f"{self.address}, {self.city}, {self.state} {self.zip_code}"


class PropertyValueHistory(Base):
    __tablename__ = "property_value_history"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    property_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("properties.id"), nullable=False
    )
    date: Mapped[date] = mapped_column(Date, nullable=False)
    value: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)
    source: Mapped[str] = mapped_column(String(50), default="manual")  # manual, zillow
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)

    # Relationships
    property: Mapped["Property"] = relationship("Property", back_populates="value_history")
