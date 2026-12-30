"""app.timeutils.utcnow() replaces the deprecated datetime.utcnow() (ROADMAP ENG-15).

It must return the same naive UTC value, because every DateTime column stores
naive UTC and an aware value can't be compared with them.
"""
import re
import warnings
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.database import Base
from app.models import Account
from app.timeutils import utcnow


def test_utcnow_is_naive_utc_like_the_old_call():
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", DeprecationWarning)
        old = datetime.utcnow()
    new = utcnow()
    assert new.tzinfo is None
    assert abs(new - old) < timedelta(seconds=5)
    assert abs(new - datetime.now(timezone.utc).replace(tzinfo=None)) < timedelta(seconds=5)


def test_utcnow_compares_with_stored_naive_values():
    stored = datetime(2026, 1, 1, 12, 0)  # as read back from a DateTime column
    assert utcnow() - stored > timedelta(0)


async def test_model_defaults_store_naive_utc(tmp_path):
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path}/t.db")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    async with async_sessionmaker(engine, expire_on_commit=False)() as db:
        account = Account(name="Checking")
        db.add(account)
        await db.commit()
        await db.refresh(account)
        assert account.created_at.tzinfo is None
        assert abs(account.created_at - utcnow()) < timedelta(minutes=1)
    await engine.dispose()


def test_calling_the_deprecated_function_fails_the_tests():
    """pyproject's filterwarnings turns it into an error in our own code."""
    with pytest.raises(DeprecationWarning, match="utcnow"):
        datetime.utcnow()


def test_no_code_calls_the_deprecated_function():
    offenders = [
        f"{path}:{number}"
        for root in ("app", "tasks", "tests", "scripts")
        for path in Path(root).rglob("*.py")
        if path.name not in {"test_timeutils.py", "test_totals_characterization.py"}
        for number, line in enumerate(path.read_text().splitlines(), 1)
        if re.search(r"datetime\.utcnow\b", line) and "timeutils" not in str(path)
    ]
    assert not offenders, "Use app.timeutils.utcnow():\n" + "\n".join(offenders)


def test_settings_still_read_the_env_file(tmp_path):
    """ENG-16: model_config keeps reading .env, as the old class Config did."""
    from app.config import Settings

    source = Path("app/config.py").read_text()
    assert 'model_config = SettingsConfigDict(env_file=".env")' in source
    assert "class Config" not in source
    env = tmp_path / "custom.env"
    env.write_text("SYNC_INTERVAL_HOURS=7\nAUTH_USERNAME=someone\n")
    settings = Settings(_env_file=env)
    assert settings.sync_interval_hours == 7
    assert settings.auth_username == "someone"
