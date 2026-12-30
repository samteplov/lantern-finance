"""Daily jobs at a fixed local time (ROADMAP ENG-4) and job health (ENG-5)."""
import asyncio
from contextlib import asynccontextmanager
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest
from sqlalchemy import select

from app.database import get_db
from app.models import AppSettings
from app.services import job_status
from app.services.job_status import health_payload, load_statuses, record_job
from app.timeutils import utcnow
from tests.test_job_order import load_tasks
from tests.test_page_smoke import client, smoke_app  # noqa: F401 (fixtures)
from tests.test_ui_bugs_v02 import with_db


def session_factory(client):  # noqa: F811
    @asynccontextmanager
    async def session():
        agen = client.app.dependency_overrides[get_db]()
        db = await agen.__anext__()
        try:
            yield db
        finally:
            await agen.aclose()
    return session


def clear_job_rows(client):  # noqa: F811
    async def clear(db):
        for row in (await db.execute(select(AppSettings).where(
                AppSettings.key.like("job_status:%") | (AppSettings.key == "daily_jobs_last_date")))).scalars():
            await db.delete(row)
        await db.commit()
    with_db(client, clear)


# ---- ENG-4: the schedule

def test_beat_checks_every_15_minutes_and_keeps_shorter_sync_intervals(monkeypatch):
    load_tasks(monkeypatch)
    from tasks import beat_schedule

    daily = beat_schedule(SimpleNamespace(sync_interval_hours=24))
    assert list(daily) == ["daily-jobs-check"]
    assert daily["daily-jobs-check"] == {"task": "tasks.sync_tasks.run_daily_jobs_if_due", "schedule": 900}
    six = beat_schedule(SimpleNamespace(sync_interval_hours=6))
    assert six["sync-accounts-interval"]["schedule"] == 6 * 3600
    assert "sync-accounts-interval" not in beat_schedule(SimpleNamespace(sync_interval_hours=48))


def test_daily_jobs_run_once_per_local_day_after_the_hour(client, monkeypatch):  # noqa: F811
    sync_tasks = load_tasks(monkeypatch)
    clear_job_rows(client)
    runs, records = [], []

    async def run_daily():
        runs.append(clock["now"])
        return {"sync": {}, "prices": {}, "net_worth": {}}

    async def record(name, result=None, *, ok=None):
        records.append(name)
        return result
    clock = {"now": datetime(2026, 12, 28, 3, 59)}
    monkeypatch.setattr(sync_tasks, "task_session", session_factory(client))
    monkeypatch.setattr(sync_tasks, "_run_daily_jobs", run_daily)
    monkeypatch.setattr(sync_tasks, "_record", record)
    monkeypatch.setattr(sync_tasks, "local_now", lambda: clock["now"])

    def check():
        return asyncio.run(sync_tasks._daily_jobs_if_due(4))

    assert check()["skipped"]                      # 03:59: not yet
    clock["now"] = datetime(2026, 12, 28, 4, 0)
    assert check()["date"] == "2026-12-28" and len(runs) == 1
    clock["now"] = datetime(2026, 12, 28, 4, 15)
    assert check()["skipped"] and len(runs) == 1   # once a day, restarts included (stored)
    clock["now"] = datetime(2026, 12, 29, 11, 30)  # off at 4 am: catches up
    assert "skipped" not in check() and len(runs) == 2
    assert records.count("scheduler") == 4         # every check is a heartbeat


# ---- ENG-5: job status

def test_job_status_from_records(client):  # noqa: F811
    clear_job_rows(client)

    async def run(db):
        fresh = health_payload(await load_statuses(db))
        for name in ("scheduler", "sync", "prices", "net_worth"):
            await record_job(db, name, {"ok": 1})
        healthy = health_payload(await load_statuses(db))
        # A failure after a success: failing, but not stale until the success ages.
        await record_job(db, "prices", {"error": "Yahoo said no; token=abc123"})
        statuses = {s.name: s for s in await load_statuses(db)}
        failing = statuses["prices"]
        future = utcnow() + timedelta(hours=49)
        later = health_payload(await load_statuses(db, now=future), now=future)
        # A partial sync (stats present) still counts as a run.
        await record_job(db, "sync", {"error": "1 account failed", "stats": {}})
        partial = {s.name: s for s in await load_statuses(db)}["sync"]
        return fresh, healthy, failing, later, partial
    fresh, healthy, failing, later, partial = with_db(client, run)
    assert fresh[0] is False and fresh[1]["jobs"]["scheduler"]["ok"] is False
    assert healthy[0] is True and healthy[1]["status"] == "healthy"
    assert failing.failing and not failing.stale and failing.last_error.startswith("Yahoo said no")
    assert later[0] is False and later[1]["jobs"]["net_worth"]["ok"] is False
    assert partial.last_success and not partial.stale
    # Public payload: ages and flags, no error text.
    assert "Yahoo" not in str(healthy[1]) and "Yahoo" not in str(later[1])


def test_sync_is_not_applicable_without_simplefin(client, monkeypatch):  # noqa: F811
    async def run(db):
        row = (await db.execute(select(AppSettings).where(AppSettings.key == "simplefin_access_url"))).scalar()
        if row:
            await db.delete(row)
            await db.commit()
        return {s.name: s for s in await load_statuses(db)}["sync"]
    sync = with_db(client, run)
    assert not sync.applicable and not sync.stale


def test_sync_limit_follows_the_interval(monkeypatch):
    monkeypatch.setattr(job_status, "get_settings", lambda: SimpleNamespace(sync_interval_hours=6))
    assert job_status.max_age("sync") == timedelta(hours=12)
    monkeypatch.setattr(job_status, "get_settings", lambda: SimpleNamespace(sync_interval_hours=72))
    assert job_status.max_age("sync") == timedelta(hours=48)


def test_health_jobs_route_and_settings_card(client, monkeypatch):  # noqa: F811
    import app.main as main

    monkeypatch.setattr(main, "async_session_maker", session_factory(client))
    clear_job_rows(client)
    stale = client.get("/health/jobs")
    assert stale.status_code == 503 and stale.json()["status"] == "stale"

    async def all_ok(db):
        for name in ("scheduler", "sync", "prices", "net_worth"):
            await record_job(db, name, {})
    with_db(client, all_ok)
    ok = client.get("/health/jobs")
    assert ok.status_code == 200 and set(ok.json()["jobs"]) == {"scheduler", "sync", "prices", "net_worth"}
    # Public, like /health.
    from fastapi.testclient import TestClient
    assert TestClient(client.app, base_url="https://testserver").get("/health/jobs").status_code == 200
    page = client.get("/settings/").text
    assert "System status" in page and "Net-worth snapshot" in page and "04:00" in page


@pytest.mark.parametrize("result,ok", [({}, True), ({"error": "x"}, False), ({"error": "x", "stats": {}}, True)])
def test_succeeded(result, ok):
    assert job_status.succeeded(result) is ok


# ---- review follow-ups: the claim, failure rules, the real _record

def _claim_env(client, monkeypatch):  # noqa: F811
    sync_tasks = load_tasks(monkeypatch)
    clear_job_rows(client)
    monkeypatch.setattr(sync_tasks, "task_session", session_factory(client))
    return sync_tasks


def _stored(client):  # noqa: F811
    async def read(db):
        return (await db.execute(select(AppSettings.value).where(
            AppSettings.key == "daily_jobs_last_date"))).scalar()
    return with_db(client, read)


def test_claim_is_atomic_and_done_days_are_skipped(client, monkeypatch):  # noqa: F811
    sync_tasks = _claim_env(client, monkeypatch)

    async def run(db):
        first = await sync_tasks._claim_daily_run(db, "2026-12-28")
        second = await sync_tasks._claim_daily_run(db, "2026-12-28")  # still running
        return first, second
    first, second = with_db(client, run)
    assert first.startswith("2026-12-28|running|") and second is None

    # A check that read the old value before the first claim landed loses the swap.
    async def stale_swap(db):
        from sqlalchemy import update
        result = await db.execute(update(AppSettings).where(
            AppSettings.key == "daily_jobs_last_date", AppSettings.value == "an older value").values(value="x"))
        await db.commit()
        return result.rowcount
    assert with_db(client, stale_swap) == 0


def test_a_run_marks_the_day_done_and_a_dead_run_is_retried(client, monkeypatch):  # noqa: F811
    sync_tasks = _claim_env(client, monkeypatch)
    runs = []

    async def run_daily():
        runs.append(1)
        return {}
    monkeypatch.setattr(sync_tasks, "_run_daily_jobs", run_daily)

    async def claim(db, **kw):
        return await sync_tasks._claim_daily_run(db, "2026-12-28", **kw)
    token = with_db(client, claim)
    asyncio.run(sync_tasks._run_claimed(token))
    assert _stored(client).startswith("2026-12-28|done|") and runs == [1]
    assert with_db(client, claim) is None                    # done today
    assert with_db(client, lambda db: claim(db, force=True))  # the manual run still may

    # A run that died 3 hours ago (still "running") is taken over.
    async def dead(db):
        row = (await db.execute(select(AppSettings).where(AppSettings.key == "daily_jobs_last_date"))).scalar_one()
        row.value = f"2026-12-28|running|{(utcnow() - timedelta(hours=3)).isoformat()}"
        await db.commit()
    with_db(client, dead)
    assert with_db(client, claim).startswith("2026-12-28|running|")


def test_manual_run_skips_while_a_run_is_going(client, monkeypatch):  # noqa: F811
    sync_tasks = _claim_env(client, monkeypatch)
    calls = []

    async def run_daily():
        calls.append(1)
        return {"sync": {}}
    monkeypatch.setattr(sync_tasks, "_run_daily_jobs", run_daily)
    with_db(client, lambda db: sync_tasks._claim_daily_run(db, sync_tasks.local_now().date().isoformat()))
    assert asyncio.run(sync_tasks._run_daily_jobs_now())["skipped"] and calls == []


def test_older_bare_date_reads_as_done():
    import tasks.sync_tasks as st
    assert st._parse_claim("2026-12-28") == ("2026-12-28", "done", None)
    assert st._parse_claim(None) == (None, None, None)


@pytest.mark.parametrize("stats,ok", [
    ({"accounts_failed": 3, "accounts_created": 0, "accounts_updated": 0}, False),
    ({"accounts_failed": 1, "accounts_created": 0, "accounts_updated": 2}, True),
])
def test_a_sync_where_every_account_failed_is_a_failure(stats, ok):
    assert job_status.succeeded({"error": "x", "stats": stats}) is ok


def test_sync_limit_when_only_the_daily_run_syncs(monkeypatch):
    monkeypatch.setattr(job_status, "get_settings", lambda: SimpleNamespace(sync_interval_hours=0))
    assert job_status.max_age("sync") == timedelta(hours=48)


def test_daily_jobs_hour_is_range_checked():
    from pydantic import ValidationError

    from app.config import Settings
    with pytest.raises(ValidationError):
        Settings(daily_jobs_hour=24)


def test_price_refresh_that_priced_nothing_is_a_failure(client, monkeypatch):  # noqa: F811
    sync_tasks = _claim_env(client, monkeypatch)

    async def none_updated(self, *a, **k):
        return 0
    monkeypatch.setattr(sync_tasks.StockPriceService, "update_all_holdings", none_updated)
    result = asyncio.run(sync_tasks._refresh_all_holding_prices())
    assert "error" in result and not job_status.succeeded(result)  # the seed has holdings


def test_real_record_writes_status_and_skips_unconfigured_sync(client, monkeypatch):  # noqa: F811
    sync_tasks = _claim_env(client, monkeypatch)
    asyncio.run(sync_tasks._record("prices", {"error": "Yahoo down"}))
    asyncio.run(sync_tasks._record("sync", {"error": sync_tasks.NOT_CONFIGURED}))

    async def read(db):
        return {s.name: s for s in await load_statuses(db)}
    statuses = with_db(client, read)
    assert statuses["prices"].last_error == "Yahoo down" and statuses["prices"].last_success is None
    assert statuses["sync"].last_failure is None
