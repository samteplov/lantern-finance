"""Load the household's time zone (ROADMAP C-9) from AppSettings into app.timeutils."""
import logging

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import AppSettings
from app.timeutils import APP_TIMEZONE_SETTING, app_timezone_name, set_app_timezone

logger = logging.getLogger(__name__)


async def load_app_timezone(db: AsyncSession) -> None:
    """Read the saved zone; a missing table or row leaves the default (server local time)."""
    try:
        value = await db.scalar(select(AppSettings.value).where(AppSettings.key == APP_TIMEZONE_SETTING))
    except Exception:  # e.g. before the first migration; never block startup or a task
        logger.warning("Could not read the time zone setting; using server time", exc_info=True)
        await db.rollback()  # don't leave the caller's session in a failed transaction
        return
    set_app_timezone(value)
    if value and app_timezone_name() is None:
        logger.warning("Saved time zone %r is not a known zone; using server time", value)
