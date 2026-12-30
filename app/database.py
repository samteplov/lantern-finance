import logging

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine, async_sessionmaker
from sqlalchemy.orm import DeclarativeBase
from tenacity import retry, stop_after_attempt, wait_exponential, before_sleep_log
from app.config import get_settings

logger = logging.getLogger(__name__)


class Base(DeclarativeBase):
    pass


engine = create_async_engine(
    get_settings().database_url,
    echo=False,
    pool_pre_ping=True,
)

async_session_maker = async_sessionmaker(
    engine,
    class_=AsyncSession,
    expire_on_commit=False,
)


async def get_db():
    async with async_session_maker() as session:
        try:
            yield session
        finally:
            await session.close()


# Shared with any other startup step that needs to ride out the same
# transient DNS/network hiccups right after a host reboot (see wait_for_db
# and app/main.py's seed_default_categories call).
db_startup_retry = retry(
    stop=stop_after_attempt(10),
    wait=wait_exponential(multiplier=1, min=1, max=15),
    before_sleep=before_sleep_log(logger, logging.WARNING),
    reraise=True,
)


@db_startup_retry
async def wait_for_db():
    """Retry the first DB connection at startup to ride out transient
    DNS/network hiccups (e.g. right after a host reboot) instead of
    crashing the app process on the first failed attempt."""
    async with engine.connect() as conn:
        await conn.execute(text("SELECT 1"))
