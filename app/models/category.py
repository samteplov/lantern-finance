import uuid
from datetime import datetime
from sqlalchemy import String, ForeignKey, DateTime, Boolean
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship
from app.database import Base
from app.timeutils import utcnow


class Category(Base):
    __tablename__ = "categories"
    INVESTMENT_FLOW_NONE = "none"
    INVESTMENT_FLOW_CONTRIBUTION = "contribution"
    INVESTMENT_FLOW_EMPLOYER_MATCH = "employer_match"
    INVESTMENT_FLOW_WITHDRAWAL = "withdrawal"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    parent_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("categories.id"), nullable=True
    )
    color: Mapped[str] = mapped_column(String(7), default="#6B7280")
    # Controls whether transactions in this category are included in dashboard summaries
    include_in_income: Mapped[bool] = mapped_column(Boolean, default=True)
    include_in_spending: Mapped[bool] = mapped_column(Boolean, default=True)
    # Controls how this category is used in investment cash-flow analytics.
    investment_flow_type: Mapped[str] = mapped_column(
        String(30), nullable=False, default=INVESTMENT_FLOW_NONE
    )
    # Controls whether transactions are included in real-estate cash flow summaries
    include_in_real_estate_income: Mapped[bool] = mapped_column(Boolean, default=False)
    include_in_real_estate_expense: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime, default=utcnow
    )

    # Relationships
    parent: Mapped["Category | None"] = relationship(
        "Category", remote_side=[id], back_populates="children"
    )
    children: Mapped[list["Category"]] = relationship(
        "Category", back_populates="parent"
    )
    transactions: Mapped[list["Transaction"]] = relationship(
        "Transaction", back_populates="category"
    )
    rules: Mapped[list["CategoryRule"]] = relationship(
        "CategoryRule", back_populates="category", cascade="all, delete-orphan", passive_deletes=True
    )

    @property
    def full_name(self) -> str:
        if self.parent:
            return f"{self.parent.name} > {self.name}"
        return self.name

    @classmethod
    def flag_conflicts(cls, include_in_income: bool, include_in_spending: bool,
                       investment_flow_type: str | None) -> list[str]:
        """Flag combinations the totals can't honor (ROADMAP C-13).

        Income totals only count categories with spending off, so "income and
        spending" silently drops the income. Contribution, match and withdrawal
        categories are counted in Saved & invested; also counting them as
        spending or income counts the same money twice (a $2,000 HYSA
        withdrawal would add $2,000 to Spending).
        """
        problems = []
        has_flow = bool(investment_flow_type) and investment_flow_type != cls.INVESTMENT_FLOW_NONE
        if has_flow:
            label = {
                cls.INVESTMENT_FLOW_CONTRIBUTION: "A contribution",
                cls.INVESTMENT_FLOW_EMPLOYER_MATCH: "An employer match",
                cls.INVESTMENT_FLOW_WITHDRAWAL: "A withdrawal",
            }.get(investment_flow_type, "An investment flow")
            if include_in_spending:
                problems.append(f"{label} category is counted in Saved & invested, so it can't also count as spending.")
            if include_in_income:
                problems.append(f"{label} category is counted in Saved & invested, so it can't also count as income.")
        elif include_in_income and include_in_spending:
            problems.append("A category can count as income or as spending, not both: "
                            "with both on, its income is ignored.")
        return problems

    @property
    def flag_warnings(self) -> list[str]:
        """Conflicts in this category's saved flags, for the Categories page badges."""
        return self.flag_conflicts(self.include_in_income, self.include_in_spending, self.investment_flow_type)

    @property
    def investment_flow_type_label(self) -> str:
        if self.investment_flow_type == self.INVESTMENT_FLOW_CONTRIBUTION:
            return "Contribution"
        if self.investment_flow_type == self.INVESTMENT_FLOW_EMPLOYER_MATCH:
            return "Employer Match"
        if self.investment_flow_type == self.INVESTMENT_FLOW_WITHDRAWAL:
            return "Withdrawal"
        return "None"
