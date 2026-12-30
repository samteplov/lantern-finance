import uuid
from datetime import datetime
from sqlalchemy import String, ForeignKey, DateTime, Boolean, Integer, Index
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship
from app.database import Base
from app.timeutils import utcnow


class CategoryRule(Base):
    __tablename__ = "category_rules"

    MATCH_CONTAINS = "contains"
    MATCH_WORD = "word"
    MATCH_STARTS_WITH = "starts_with"
    MATCH_EXACT = "exact"
    MATCH_REGEX = "regex"
    ALL_MATCH_TYPES = {
        MATCH_CONTAINS,
        MATCH_WORD,
        MATCH_STARTS_WITH,
        MATCH_EXACT,
        MATCH_REGEX,
    }

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    category_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("categories.id", ondelete="CASCADE"), nullable=False
    )
    pattern: Mapped[str] = mapped_column(String(255), nullable=False)
    match_type: Mapped[str] = mapped_column(String(20), nullable=False, default=MATCH_CONTAINS)
    # Blocks this rule's category from matching a transaction, regardless of
    # any include rule's priority - always evaluated before include rules.
    is_exclusion: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    # Lower priority wins among include rules; ties break toward the longer/more specific pattern.
    priority: Mapped[int] = mapped_column(Integer, nullable=False, default=100)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)

    category: Mapped["Category"] = relationship("Category", back_populates="rules")

    __table_args__ = (
        Index("ix_category_rules_category_id", "category_id"),
        Index("ix_category_rules_is_exclusion_priority", "is_exclusion", "priority"),
    )
