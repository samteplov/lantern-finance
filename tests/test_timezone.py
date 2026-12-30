"""ROADMAP C-9: the household's time zone, set on the Settings page.

Containers run in UTC, so before this every evening in the US was dated a day
ahead: snapshots, "today" for month-to-date totals, and bank timestamps.
"""
import asyncio
import datetime as dt
from datetime import date, timezone

import pytest
from sqlalchemy import select

import app.timeutils as timeutils
from app.models import AppSettings
from app.timeutils import (
    APP_TIMEZONE_SETTING,
    app_timezone_name,
    local_from_timestamp,
    local_today,
    set_app_timezone,
)
from tests.test_page_smoke import client, smoke_app  # noqa: F401 (fixtures)

# 9:30 pm in New York on Dec 26 is 02:30 UTC on Dec 27.
HTMX = {"Origin": "https://testserver", "HX-Request": "true"}
NY_EVENING_UTC = dt.datetime(2026, 12, 27, 2, 30, tzinfo=timezone.utc)


def freeze(monkeypatch, moment):
    class Frozen(dt.datetime):
        @classmethod
        def now(cls, tz=None):
            return moment.astimezone(tz) if tz else moment.replace(tzinfo=None)

    monkeypatch.setattr(timeutils, "datetime", Frozen)


def test_default_is_the_server_clock(monkeypatch):
    freeze(monkeypatch, NY_EVENING_UTC)
    assert app_timezone_name() is None
    assert local_today() == date(2026, 12, 27)  # unchanged behaviour until set


def test_new_york_evening_is_still_the_26th(monkeypatch):
    freeze(monkeypatch, NY_EVENING_UTC)
    set_app_timezone("America/New_York")
    assert app_timezone_name() == "America/New_York"
    assert local_today() == date(2026, 12, 26)


@pytest.mark.parametrize("name", ["", "   ", "Not/AZone", "../etc/passwd", None])
def test_unknown_zone_falls_back_to_default(name):
    set_app_timezone("America/New_York")
    set_app_timezone(name)
    assert app_timezone_name() is None


def test_bank_timestamps():
    evening = NY_EVENING_UTC.timestamp()
    date_only = dt.datetime(2026, 12, 27, tzinfo=timezone.utc).timestamp()
    set_app_timezone("America/New_York")
    assert local_from_timestamp(evening) == dt.datetime(2026, 12, 26, 21, 30)
    # Exactly midnight UTC is a date the bank sent, not a moment: keep it.
    assert local_from_timestamp(date_only).date() == date(2026, 12, 27)
    set_app_timezone(None)
    assert local_from_timestamp(evening) == dt.datetime.fromtimestamp(evening)


async def test_simplefin_dates_follow_the_zone(monkeypatch):
    import httpx

    from app.services import simplefin

    payload = {"accounts": [{
        "id": "acct", "name": "Checking", "currency": "USD", "balance": "10.00",
        "balance-date": int(NY_EVENING_UTC.timestamp()),
        "org": {"name": "Bank"},
        "transactions": [{"id": "t1", "posted": int(NY_EVENING_UTC.timestamp()),
                          "amount": "-5.00", "description": "Dinner"}],
    }]}
    real_client = httpx.AsyncClient

    def factory(**kwargs):
        return real_client(transport=httpx.MockTransport(lambda request: httpx.Response(200, json=payload)),
                           **kwargs)

    monkeypatch.setattr(simplefin.httpx, "AsyncClient", factory)
    set_app_timezone("America/New_York")
    parsed = await simplefin.SimpleFINClient("https://user:pass@bridge.simplefin.org/simplefin").fetch_accounts()
    assert parsed[0].transactions[0].posted.date() == date(2026, 12, 26)
    assert parsed[0].balance_date.date() == date(2026, 12, 26)


def test_settings_page_and_save(client):  # noqa: F811
    page = client.get("/settings/")
    assert page.status_code == 200
    assert 'name="timezone"' in page.text and "America/New_York" in page.text
    assert "Not set" in page.text

    bad = client.post("/settings/timezone", data={"timezone": "Mars/Base"}, headers=HTMX)
    assert bad.status_code == 400
    assert app_timezone_name() is None

    ok = client.post("/settings/timezone", data={"timezone": "America/New_York"}, headers=HTMX)
    assert ok.status_code == 200 and ok.headers.get("HX-Refresh") == "true"
    assert app_timezone_name() == "America/New_York"
    page = client.get("/settings/")
    assert '<option value="America/New_York" selected>' in page.text
    assert "Local time now" in page.text


def test_saved_zone_is_loaded_by_tasks_and_startup(tmp_path):
    from sqlalchemy.ext.asyncio import async_sessionmaker

    from app.app_timezone import load_app_timezone
    from tests.seed_data import make_database

    engine, cleanup = make_database("sqlite", tmp_path)
    try:
        async def run():
            async with async_sessionmaker(engine)() as db:
                await load_app_timezone(db)  # no row: default
                assert app_timezone_name() is None
                db.add(AppSettings(key=APP_TIMEZONE_SETTING, value="America/Chicago"))
                await db.commit()
                await load_app_timezone(db)
                assert app_timezone_name() == "America/Chicago"
                saved = await db.scalar(select(AppSettings.value).where(AppSettings.key == APP_TIMEZONE_SETTING))
                assert saved == "America/Chicago"
        asyncio.run(run())
    finally:
        cleanup()


def test_each_celery_task_loads_the_zone(tmp_path, monkeypatch):
    """task_session() reads the saved zone, so a change on the Settings page
    reaches the worker without a restart."""
    import tasks.sync_tasks as sync_tasks
    from sqlalchemy.ext.asyncio import async_sessionmaker
    from tests.seed_data import make_database

    engine, cleanup = make_database("sqlite", tmp_path)
    try:
        async def run():
            async with async_sessionmaker(engine)() as db:
                db.add(AppSettings(key=APP_TIMEZONE_SETTING, value="America/Denver"))
                await db.commit()
            async with sync_tasks.task_session():
                return app_timezone_name()

        # task_session disposes its engine; hand it ours and let cleanup() dispose it.
        monkeypatch.setattr(sync_tasks, "create_async_engine", lambda *a, **k: engine)
        assert asyncio.run(run()) == "America/Denver"
    finally:
        cleanup()


def test_app_startup_loads_the_zone(tmp_path, monkeypatch):
    """The real lifespan, with the real loader, on a database holding a saved zone."""
    import app.main as main
    from sqlalchemy.ext.asyncio import async_sessionmaker
    from tests.seed_data import make_database

    engine, cleanup = make_database("sqlite", tmp_path)

    async def nothing():
        return None

    try:
        async def run():
            async with async_sessionmaker(engine)() as db:
                db.add(AppSettings(key=APP_TIMEZONE_SETTING, value="America/Phoenix"))
                await db.commit()
            async with main.lifespan(main.app):
                return app_timezone_name()

        monkeypatch.setattr(main, "async_session_maker", async_sessionmaker(engine))
        monkeypatch.setattr(main, "wait_for_db", nothing)
        monkeypatch.setattr(main, "_seed_default_categories_with_retry", nothing)
        assert asyncio.run(run()) == "America/Phoenix"
    finally:
        cleanup()


def test_an_unknown_saved_zone_falls_back_and_logs(tmp_path, caplog):
    from sqlalchemy.ext.asyncio import async_sessionmaker

    from app.app_timezone import load_app_timezone
    from tests.seed_data import make_database

    engine, cleanup = make_database("sqlite", tmp_path)
    try:
        async def run():
            async with async_sessionmaker(engine)() as db:
                db.add(AppSettings(key=APP_TIMEZONE_SETTING, value="Mars/Base"))
                await db.commit()
                await load_app_timezone(db)

        set_app_timezone("America/New_York")
        asyncio.run(run())
        assert app_timezone_name() is None
        assert "Mars/Base" in caplog.text
    finally:
        cleanup()


def test_settings_page_picks_up_a_zone_saved_elsewhere(client):  # noqa: F811
    client.post("/settings/timezone", data={"timezone": "America/Chicago"}, headers=HTMX)
    set_app_timezone(None)  # as in a process that hasn't reloaded it
    client.get("/settings/")
    assert app_timezone_name() == "America/Chicago"


def test_a_date_only_balance_keeps_its_date():
    """Midnight UTC is a date the bank sent: an evening sync in New York keeps it."""
    date_only = dt.datetime(2026, 12, 27, tzinfo=timezone.utc).timestamp()
    set_app_timezone("America/New_York")
    assert local_from_timestamp(date_only) == dt.datetime(2026, 12, 27, 0, 0)
