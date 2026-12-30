"""Sync results report what SimpleFIN and the database actually did.

ROADMAP B-5: SimpleFIN's top-level ``errors`` (and newer ``errlist``) were
ignored, so an institution that needed re-authentication looked like a clean
sync. ROADMAP B-6: when the sync's final commit failed, recording the error hit
the same failed session and the manual Sync button returned a 500.
"""
import asyncio
from types import SimpleNamespace

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.database import Base, get_db
from app.models import AppSettings
from app.routers import settings as settings_router_module
from app.services import simplefin
from app.services.simplefin import SimpleFINClient, parse_protocol_errors
from app.services.sync import SyncService, sync_error_summary

REAUTH = "Connection to Chase may need attention. Sign in at SimpleFIN Bridge."


# ---------------------------------------------------------------- parsing (B-5)

def test_protocol_errors_from_strings_and_errlist():
    data = {"errors": [REAUTH, "  extra   spaces  "],
            "errlist": [{"code": "gen.auth", "msg": "Wells Fargo: re-authenticate"}, {"code": "only.code"}]}
    assert parse_protocol_errors(data) == [REAUTH, "extra spaces", "Wells Fargo: re-authenticate", "only.code"]


@pytest.mark.parametrize("data", [{}, {"errors": []}, {"errors": None}, {"errors": "not a list"}, [], None])
def test_no_protocol_errors(data):
    assert parse_protocol_errors(data) == []


def test_protocol_errors_are_redacted_deduplicated_and_bounded():
    data = {"errors": ["failed https://user:secret@bridge.simplefin.org/x"] * 3
            + [f"message {i}" for i in range(30)] + ["x" * 1000]}
    messages = parse_protocol_errors(data)
    assert "secret" not in messages[0]
    assert len(messages) == simplefin.MAX_PROTOCOL_ERRORS
    assert len(set(messages)) == len(messages)
    long = parse_protocol_errors({"errors": ["y" * 1000]})[0]
    assert len(long) == simplefin.MAX_PROTOCOL_ERROR_LENGTH


async def test_fetch_accounts_keeps_the_messages_and_still_returns_accounts(monkeypatch):
    real_client = httpx.AsyncClient
    payload = {"errors": [REAUTH], "accounts": [{
        "id": "acct-1", "name": "Checking", "org": {"name": "Bank"}, "balance": "10.00",
        "balance-date": 1765000000, "transactions": [],
    }]}

    def factory(**kwargs):
        return real_client(transport=httpx.MockTransport(lambda request: httpx.Response(200, json=payload)),
                           **kwargs)

    monkeypatch.setattr(simplefin.httpx, "AsyncClient", factory)
    client = SimpleFINClient("https://user:pass@bridge.simplefin.org/simplefin")
    accounts = await client.fetch_accounts()
    assert [a.id for a in accounts] == ["acct-1"]
    assert client.last_errors == [REAUTH]


def test_a_new_client_has_no_errors():
    assert SimpleFINClient().last_errors == []


# ---------------------------------------------------------------- summary (B-5)

@pytest.mark.parametrize("stats, expected", [
    ({"accounts_failed": 0, "institution_errors": []}, ""),
    ({"accounts_failed": 2}, "2 account(s) failed during sync"),
    ({"accounts_failed": 0, "institution_errors": ["A", "B"]}, "SimpleFIN reported: A; B"),
    ({"accounts_failed": 1, "institution_errors": ["A"]}, "1 account(s) failed during sync; SimpleFIN reported: A"),
])
def test_sync_error_summary(stats, expected):
    assert sync_error_summary(stats) == expected


async def test_sync_all_reports_institution_errors(db):
    client = SimpleNamespace(last_errors=[REAUTH])

    async def fetch_accounts(start_date=None):
        return []

    client.fetch_accounts = fetch_accounts
    stats = await SyncService(db, client).sync_all()
    assert stats["institution_errors"] == [REAUTH]
    assert stats["accounts_failed"] == 0


async def test_sync_all_works_with_a_client_without_last_errors(db):
    """Older or fake clients without the attribute keep working."""
    async def fetch_accounts(start_date=None):
        return []

    stats = await SyncService(db, SimpleNamespace(fetch_accounts=fetch_accounts)).sync_all()
    assert stats["institution_errors"] == []


# ---------------------------------------------------------------- manual sync route

@pytest.fixture
async def db(tmp_path):
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path}/sync.db")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    async with async_sessionmaker(engine, expire_on_commit=False)() as session:
        session.add(AppSettings(key="simplefin_access_url", value="encrypted"))
        await session.commit()
        yield session
    await engine.dispose()


def client_for(db):
    app = FastAPI()
    app.include_router(settings_router_module.router)

    async def override():
        yield db

    app.dependency_overrides[get_db] = override
    return TestClient(app, raise_server_exceptions=False)


async def setting(db, key):
    db.expire_all()
    row = (await db.execute(select(AppSettings).where(AppSettings.key == key))).scalar_one_or_none()
    return row.value if row else None


def fake_sync(monkeypatch, behavior):
    monkeypatch.setattr(SimpleFINClient, "decrypt_credentials", staticmethod(lambda value: "https://u:p@x/y"))

    async def sync_all(self, start_date=None):
        return await behavior(self)

    monkeypatch.setattr(SyncService, "sync_all", sync_all)


def clean_stats(**overrides):
    stats = {"accounts_created": 0, "accounts_updated": 2, "accounts_failed": 0, "transactions_created": 5,
             "transactions_skipped": 0, "transfers_flagged": 0, "balances_recorded": 2, "account_errors": [],
             "institution_errors": []}
    stats.update(overrides)
    return stats


async def test_manual_sync_shows_institution_problems_and_keeps_them_as_the_last_error(db, monkeypatch):
    async def behavior(service):
        return clean_stats(institution_errors=[REAUTH])

    fake_sync(monkeypatch, behavior)
    response = client_for(db).post("/settings/sync")
    assert response.status_code == 200
    assert "Sync Complete!" in response.text
    assert "SimpleFIN reported a problem" in response.text
    assert REAUTH in response.text
    assert await setting(db, "last_sync_error") == f"SimpleFIN reported: {REAUTH}"
    assert await setting(db, "last_sync_time")


async def test_clean_manual_sync_still_clears_the_last_error(db, monkeypatch):
    db.add(AppSettings(key="last_sync_error", value="old problem"))
    await db.commit()

    async def behavior(service):
        return clean_stats()

    fake_sync(monkeypatch, behavior)
    response = client_for(db).post("/settings/sync")
    assert response.status_code == 200
    assert "SimpleFIN reported a problem" not in response.text
    assert await setting(db, "last_sync_error") == ""


async def test_failed_accounts_message_is_unchanged(db, monkeypatch):
    async def behavior(service):
        return clean_stats(accounts_failed=1, account_errors=[{"account_name": "Card", "error": "boom"}])

    fake_sync(monkeypatch, behavior)
    response = client_for(db).post("/settings/sync")
    assert "Sync Failed" in response.text and "Card: boom" in response.text
    assert await setting(db, "last_sync_error") == "1 account(s) failed during sync"


async def test_failed_final_commit_is_reported_not_a_500(db, monkeypatch):
    """B-6: leave the session needing a rollback, as a failed commit does."""
    async def behavior(service):
        service.db.add(AppSettings(key="simplefin_access_url", value="duplicate primary key"))
        await service.db.flush()  # raises IntegrityError; the session now needs a rollback

    fake_sync(monkeypatch, behavior)
    response = client_for(db).post("/settings/sync")
    assert response.status_code == 200, response.text[:300]
    assert "Sync Failed" in response.text
    stored = await setting(db, "last_sync_error")
    assert stored and ("IntegrityError" in stored or "UNIQUE" in stored)


async def test_recording_the_error_can_fail_without_a_500(db, monkeypatch):
    async def behavior(service):
        raise RuntimeError("network down")

    async def broken_set_setting(db, key, value):
        raise RuntimeError("database gone")

    fake_sync(monkeypatch, behavior)
    monkeypatch.setattr(settings_router_module, "set_setting", broken_set_setting)
    response = client_for(db).post("/settings/sync")
    assert response.status_code == 200
    assert "network down" in response.text


# ---------------------------------------------------------------- Celery task path

async def test_scheduled_sync_keeps_institution_problems(db, monkeypatch):
    from contextlib import asynccontextmanager

    from app.config import get_settings

    # Importing the Celery app validates settings, as the worker does at boot.
    monkeypatch.setenv("SECRET_KEY", "sync-reporting-secret-key-0123456789abcdef")
    monkeypatch.setenv("AUTH_PASSWORD", "sync-reporting-password")
    get_settings.cache_clear()
    try:
        from tasks import sync_tasks
    finally:
        get_settings.cache_clear()

    @asynccontextmanager
    async def session():
        yield db

    async def behavior(service):
        return clean_stats(institution_errors=[REAUTH])

    monkeypatch.setattr(sync_tasks, "task_session", session)
    fake_sync(monkeypatch, behavior)
    result = await sync_tasks._sync_all_accounts()
    assert result["institution_errors"] == [REAUTH]
    assert await setting(db, "last_sync_error") == f"SimpleFIN reported: {REAUTH}"
    assert await setting(db, "last_sync_time")


# ---------------------------------------------------------------- transfers flagged by sync

def text(html):
    """The page text with whitespace collapsed, so template line breaks don't matter."""
    return " ".join(html.split())


async def test_manual_sync_reports_and_stores_the_transfer_count(db, monkeypatch):
    async def behavior(service):
        return clean_stats(transfers_flagged=3)

    fake_sync(monkeypatch, behavior)
    response = client_for(db).post("/settings/sync")
    assert "3 new transactions marked as transfers (left out of totals)" in text(response.text)
    assert 'href="/transactions?transfer=only"' in response.text
    assert await setting(db, "last_sync_transfers_flagged") == "3"


async def test_manual_sync_without_transfers_says_nothing_and_stores_zero(db, monkeypatch):
    db.add(AppSettings(key="last_sync_transfers_flagged", value="7"))
    await db.commit()

    async def behavior(service):
        return clean_stats()

    fake_sync(monkeypatch, behavior)
    response = client_for(db).post("/settings/sync")
    assert "Review transfers" not in response.text
    assert await setting(db, "last_sync_transfers_flagged") == "0"


async def test_partial_sync_still_reports_its_transfers(db, monkeypatch):
    """The accounts that synced are committed, and a later sync never counts
    their rows again, so the count is shown and stored even when one failed."""
    async def behavior(service):
        return clean_stats(accounts_failed=1, transfers_flagged=1,
                           account_errors=[{"account_name": "Card", "error": "boom"}])

    fake_sync(monkeypatch, behavior)
    response = client_for(db).post("/settings/sync")
    assert "Sync Failed" in response.text
    assert "added 1 new transaction marked as transfer (left out of totals)" in text(response.text)
    assert 'href="/transactions?transfer=only"' in response.text
    assert await setting(db, "last_sync_transfers_flagged") == "1"


async def test_sync_that_raises_keeps_the_previous_count(db, monkeypatch):
    db.add(AppSettings(key="last_sync_transfers_flagged", value="2"))
    await db.commit()

    async def behavior(service):
        raise RuntimeError("network down")

    fake_sync(monkeypatch, behavior)
    client_for(db).post("/settings/sync")
    assert await setting(db, "last_sync_transfers_flagged") == "2"


@pytest.mark.parametrize("stored, shown", [
    ("1", "The last sync marked 1 new transaction as transfer, which are left out of totals."),
    ("4", "The last sync marked 4 new transactions as transfers, which are left out of totals."),
    ("0", None), (None, None), ("not a number", None), ("²", None), ("-3", None),
])
async def test_settings_page_shows_the_last_count(db, stored, shown):
    db.add(AppSettings(key="last_sync_time", value="2026-12-25T06:00:00"))
    if stored is not None:
        db.add(AppSettings(key="last_sync_transfers_flagged", value=stored))
    await db.commit()
    page = client_for(db).get("/settings/")
    assert page.status_code == 200
    if shown:
        assert shown in text(page.text)
        assert 'href="/transactions?transfer=only"' in page.text
    else:
        assert "Review transfers" not in page.text


async def test_scheduled_sync_stores_the_transfer_count(db, monkeypatch):
    from contextlib import asynccontextmanager

    from app.config import get_settings

    monkeypatch.setenv("SECRET_KEY", "sync-reporting-secret-key-0123456789abcdef")
    monkeypatch.setenv("AUTH_PASSWORD", "sync-reporting-password")
    get_settings.cache_clear()
    try:
        from tasks import sync_tasks
    finally:
        get_settings.cache_clear()

    @asynccontextmanager
    async def session():
        yield db

    async def behavior(service):
        return clean_stats(transfers_flagged=2)

    monkeypatch.setattr(sync_tasks, "task_session", session)
    fake_sync(monkeypatch, behavior)
    result = await sync_tasks._sync_all_accounts()
    assert result["transfers_flagged"] == 2
    assert await setting(db, "last_sync_transfers_flagged") == "2"

    async def partial(service):
        return clean_stats(accounts_failed=1, transfers_flagged=4)

    fake_sync(monkeypatch, partial)
    result = await sync_tasks._sync_all_accounts()
    assert "error" in result
    assert await setting(db, "last_sync_transfers_flagged") == "4"


async def test_manual_sync_refreshes_todays_net_worth(db, monkeypatch):
    """C-11: Sync Now rewrites today's snapshots and net worth, as the
    scheduled sync does, even when some accounts failed."""
    calls = []

    async def snapshot(self, day):
        calls.append(("snapshot", day))

    async def net_worth(self, day):
        calls.append(("net_worth", day))

    monkeypatch.setattr(settings_router_module.CalculationService, "snapshot_daily_account_balances", snapshot)
    monkeypatch.setattr(settings_router_module.CalculationService, "calculate_and_save_net_worth", net_worth)
    for stats in (clean_stats(), clean_stats(accounts_failed=1, account_errors=[{"account_name": "Card",
                                                                                 "error": "boom"}])):
        async def behavior(service, stats=stats):
            return stats
        fake_sync(monkeypatch, behavior)
        assert client_for(db).post("/settings/sync").status_code == 200
    assert [name for name, _ in calls] == ["snapshot", "net_worth"] * 2


async def test_a_failed_net_worth_refresh_still_reports_the_sync(db, monkeypatch):
    async def broken(self, day):
        raise RuntimeError("boom")

    monkeypatch.setattr(settings_router_module.CalculationService, "snapshot_daily_account_balances", broken)

    async def behavior(service):
        return clean_stats()

    fake_sync(monkeypatch, behavior)
    response = client_for(db).post("/settings/sync")
    assert response.status_code == 200 and "Sync Complete!" in response.text
