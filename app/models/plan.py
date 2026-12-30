import uuid
from datetime import datetime
from decimal import Decimal

from sqlalchemy import DateTime, Integer, Numeric, String
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base
from app.timeutils import utcnow


class PlanSettings(Base):
    __tablename__ = "plan_settings"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    name: Mapped[str] = mapped_column(String(100), default="Default Plan")
    projection_years: Mapped[int] = mapped_column(Integer, default=10)

    cash_return_rate: Mapped[Decimal] = mapped_column(Numeric(5, 2), default=Decimal("4.00"))
    taxable_return_rate: Mapped[Decimal] = mapped_column(Numeric(5, 2), default=Decimal("7.00"))
    retirement_return_rate: Mapped[Decimal] = mapped_column(Numeric(5, 2), default=Decimal("7.00"))
    real_estate_return_rate: Mapped[Decimal] = mapped_column(Numeric(5, 2), default=Decimal("3.00"))
    liability_interest_rate: Mapped[Decimal] = mapped_column(Numeric(5, 2), default=Decimal("5.00"))
    # Property-linked loans (C-7, migration 031). A payment of 0 holds them flat.
    mortgage_interest_rate: Mapped[Decimal] = mapped_column(
        Numeric(5, 2), default=Decimal("6.00"), server_default="6.00"
    )

    monthly_cash_contribution: Mapped[Decimal] = mapped_column(Numeric(12, 2), default=Decimal("0.00"))
    monthly_taxable_contribution: Mapped[Decimal] = mapped_column(Numeric(12, 2), default=Decimal("0.00"))
    monthly_retirement_contribution: Mapped[Decimal] = mapped_column(Numeric(12, 2), default=Decimal("0.00"))
    monthly_employer_match: Mapped[Decimal] = mapped_column(Numeric(12, 2), default=Decimal("0.00"))
    monthly_real_estate_contribution: Mapped[Decimal] = mapped_column(Numeric(12, 2), default=Decimal("0.00"))
    monthly_liability_payment: Mapped[Decimal] = mapped_column(Numeric(12, 2), default=Decimal("0.00"))
    monthly_mortgage_payment: Mapped[Decimal] = mapped_column(
        Numeric(12, 2), default=Decimal("0.00"), server_default="0.00"
    )

    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, default=utcnow, onupdate=utcnow
    )
