import uuid
from datetime import datetime

from sqlalchemy import DateTime, String
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base
from app.timeutils import utcnow


class DeletedSimpleFINAccount(Base):
    """Tombstone for a deleted SimpleFIN-linked account.

    Sync looks accounts up by ``simplefin_id``; without this record a deleted
    account still present in the feed would be recreated on the next sync and
    its recent transactions re-imported without the user's edits.
    """

    __tablename__ = "deleted_simplefin_accounts"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    simplefin_id: Mapped[str] = mapped_column(String(255), unique=True, nullable=False)
    account_name: Mapped[str] = mapped_column(String(255), nullable=False)
    institution: Mapped[str | None] = mapped_column(String(255), nullable=True)
    deleted_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)
