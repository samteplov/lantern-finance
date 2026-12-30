"""ROADMAP C-11 job order (approved 12-27).

Beat starts sync, price refresh and the net-worth snapshot on independent
intervals from worker start, and Settings > Run Scheduled Jobs Now queued all
three at once, so the snapshot could use yesterday's balances and prices and
stay that way all day. Now sync and price refresh each recompute today's
snapshot when they finish, and Run Now runs the three in order in one task.
"""
import pytest

from tests.test_page_smoke import client, smoke_app  # noqa: F401 (fixtures)


def load_tasks(monkeypatch):
    from app.config import get_settings

    # Importing the Celery app validates settings, as the worker does at boot.
    # Only for the import: the logged-in test client's settings stay as they were.
    with monkeypatch.context() as env:
        env.setenv("SECRET_KEY", "job-order-secret-key-0123456789abcdefghij")
        env.setenv("AUTH_PASSWORD", "job-order-password")
        get_settings.cache_clear()
        try:
            import tasks.sync_tasks as sync_tasks
        finally:
            get_settings.cache_clear()
    return sync_tasks


@pytest.fixture
def calls(monkeypatch):
    global sync_tasks
    sync_tasks = load_tasks(monkeypatch)
    log = []

    def fake(name, result):
        async def run():
            log.append(name)
            return result
        return run

    monkeypatch.setattr(sync_tasks, "_sync_all_accounts", fake("sync", {"accounts_synced": 3}))
    monkeypatch.setattr(sync_tasks, "_refresh_all_holding_prices", fake("prices", {"updated": 22}))
    monkeypatch.setattr(sync_tasks, "_calculate_net_worth", fake("net_worth", {"net_worth": 1.0}))

    async def record(name, result=None, *, ok=None):  # ENG-5 status writes, faked
        log.append(f"record:{name}")
        return result
    monkeypatch.setattr(sync_tasks, "_record", record)
    return log, monkeypatch, fake


def test_sync_then_recomputes_net_worth(calls):
    log, _, _ = calls
    assert sync_tasks.sync_all_accounts() == {"accounts_synced": 3}
    assert log == ["sync", "record:sync", "net_worth"]


def test_price_refresh_then_recomputes_net_worth(calls):
    log, _, _ = calls
    assert sync_tasks.refresh_all_holding_prices() == {"updated": 22}
    assert log == ["prices", "record:prices", "net_worth"]


def test_a_sync_that_did_nothing_skips_the_recompute(calls):
    log, monkeypatch, fake = calls
    monkeypatch.setattr(sync_tasks, "_sync_all_accounts", fake("sync", {"error": "SimpleFIN not configured"}))
    sync_tasks.sync_all_accounts()
    assert log == ["sync", "record:sync"]


def test_a_partial_sync_still_recomputes(calls):
    log, monkeypatch, fake = calls
    monkeypatch.setattr(sync_tasks, "_sync_all_accounts",
                        fake("sync", {"error": "1 account failed", "stats": {"accounts_synced": 2}}))
    sync_tasks.sync_all_accounts()
    assert log == ["sync", "record:sync", "net_worth"]


def test_run_daily_jobs_runs_in_order(calls):
    log, monkeypatch, _ = calls

    async def run_claimed(claim):  # the claim itself: tests/test_job_health.py
        return await sync_tasks._run_daily_jobs()

    class Session:
        async def __aenter__(self):
            return None

        async def __aexit__(self, *exc):
            return False

    async def claim(db, today, *, force=False):
        return f"{today}|running|x"
    monkeypatch.setattr(sync_tasks, "task_session", Session)
    monkeypatch.setattr(sync_tasks, "_claim_daily_run", claim)
    monkeypatch.setattr(sync_tasks, "_run_claimed", run_claimed)
    result = sync_tasks.run_daily_jobs()
    assert log == ["sync", "record:sync", "prices", "record:prices", "net_worth", "record:net_worth"]
    assert set(result) == {"sync", "prices", "net_worth"}


def test_run_now_queues_one_ordered_task(client, monkeypatch):  # noqa: F811
    sync_tasks = load_tasks(monkeypatch)
    queued = []

    class FakeResult:
        id = "task-123"

    monkeypatch.setattr(sync_tasks.run_daily_jobs, "delay", lambda: queued.append(1) or FakeResult())
    for name in ("sync_all_accounts", "calculate_net_worth", "refresh_all_holding_prices"):
        monkeypatch.setattr(getattr(sync_tasks, name), "delay",
                            lambda: pytest.fail("Run Now must not queue the jobs separately"))
    response = client.post("/settings/run-scheduled-jobs", headers={"Origin": "https://testserver"})
    assert response.status_code == 200
    assert queued == [1] and "task-123" in response.text
