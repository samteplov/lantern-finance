import asyncio
import logging
from contextlib import asynccontextmanager
from datetime import date, datetime, timedelta
from tasks import celery_app
from app.timeutils import local_now, local_today, utcnow

logger = logging.getLogger(__name__)
from sqlalchemy import func, insert, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine, async_sessionmaker
from app.app_timezone import load_app_timezone
from app.config import get_settings
from app.models import AppSettings, Holding
from app.services.simplefin import SimpleFINClient, redact_secrets
from app.services.sync import TRANSFERS_FLAGGED_SETTING, SyncService, sync_error_summary
from app.services.calculations import CalculationService
from app.services.stock_prices import StockPriceService
from app.services.job_status import record_job

NOT_CONFIGURED = "SimpleFIN not configured"
DAILY_JOBS_LAST_DATE = "daily_jobs_last_date"
# A claimed run that hasn't finished after this long is taken to have died
# (worker killed mid-run) and runs again.
DAILY_RUN_TIMEOUT = timedelta(hours=2)


@asynccontextmanager
async def task_session():
    """One engine per task run, disposed when the run ends.

    Each Celery task runs in a fresh event loop (asyncio.run), so the app's
    module-level engine can't be reused. The engine must be disposed before
    the loop closes, otherwise every run leaks a pool of open connections
    bound to a dead loop in the long-lived worker process.
    """
    engine = create_async_engine(get_settings().database_url, pool_pre_ping=True)
    try:
        session_maker = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
        async with session_maker() as db:
            # The household's time zone may have changed since the last run (C-9).
            await load_app_timezone(db)
            yield db
    finally:
        await engine.dispose()


async def _get_setting(db: AsyncSession, key: str) -> str | None:
    result = await db.execute(
        select(AppSettings).where(AppSettings.key == key)
    )
    setting = result.scalar_one_or_none()
    return setting.value if setting else None


async def _set_setting(db: AsyncSession, key: str, value: str) -> None:
    result = await db.execute(
        select(AppSettings).where(AppSettings.key == key)
    )
    setting = result.scalar_one_or_none()

    if setting:
        setting.value = value
    else:
        setting = AppSettings(key=key, value=value)
        db.add(setting)

    await db.commit()


def _error_message(exc: Exception) -> str:
    msg = str(exc).strip()
    return redact_secrets(msg if msg else exc.__class__.__name__)


async def _sync_all_accounts():
    async with task_session() as db:
        encrypted = await _get_setting(db, "simplefin_access_url")
        if not encrypted:
            return {"error": NOT_CONFIGURED}

        try:
            access_url = SimpleFINClient.decrypt_credentials(encrypted)
            client = SimpleFINClient(access_url)
            sync_service = SyncService(db, client)

            stats = await sync_service.sync_all()
            summary = sync_error_summary(stats)
            # Accounts that synced are committed even when others failed.
            await _set_setting(db, TRANSFERS_FLAGGED_SETTING, str(stats.get("transfers_flagged", 0)))
            if stats.get("accounts_failed", 0) > 0:
                await _set_setting(db, "last_sync_error", summary)
                return {"error": summary, "stats": stats}

            # Every account synced; a SimpleFIN-reported problem (B-5) stays
            # visible as the last sync error instead of being cleared.
            await _set_setting(db, "last_sync_time", utcnow().isoformat())
            await _set_setting(db, "last_sync_error", summary)
            if summary:
                logger.warning("SimpleFIN sync finished with problems: %s", summary)

            return stats
        except Exception as e:
            error = _error_message(e)
            logger.error("SimpleFIN sync failed: %s", error)
            await db.rollback()
            await _set_setting(db, "last_sync_error", error)
            return {"error": error}


async def _calculate_net_worth():
    async with task_session() as db:
        try:
            calc_service = CalculationService(db)
            today = local_today()
            snapshot_result = await calc_service.snapshot_daily_account_balances(today)
            result = await calc_service.calculate_and_save_net_worth(today)

            return {
                "date": result.date.isoformat(),
                "accounts_snapshotted": snapshot_result["accounts_snapshotted"],
                "net_worth": float(result.net_worth),
                "total_assets": float(result.total_assets),
                "total_liabilities": float(result.total_liabilities),
            }
        except Exception as e:
            logger.error("Net worth calculation failed: %s", e)
            return {"error": str(e)}


async def _snapshot_daily_balances():
    async with task_session() as db:
        try:
            calc_service = CalculationService(db)
            today = local_today()
            return await calc_service.snapshot_daily_account_balances(today)
        except Exception as e:
            logger.error("Daily balance snapshot failed: %s", e)
            return {"error": str(e)}


async def _refresh_all_holding_prices():
    async with task_session() as db:
        try:
            service = StockPriceService(db)
            updated = await service.update_all_holdings()
            held = (await db.execute(
                select(func.count(Holding.id)).where(Holding.ticker.is_not(None), Holding.ticker != ""))).scalar()
            if held and not updated:
                # Every lookup failed (Yahoo and TSP catch their own errors): a
                # failure for /health/jobs, not "0 updated" (ENG-5).
                return {"updated": 0, "error": f"No prices could be fetched for any of {held} holdings"}
            return {"updated": updated}
        except Exception as e:
            error = _error_message(e)
            logger.error("Holding price refresh failed: %s", error)
            return {"error": error}


async def _then_refresh_net_worth(result: dict) -> dict:
    """Rewrite today's balance snapshots and net-worth row from fresh data (C-11).

    For sync or price refresh run on their own (the interval sync, Sync Now,
    Refresh Prices): the daily run does all three in order (ENG-4), but these
    also change today's balances, so today's row is recomputed after them.
    """
    if isinstance(result, dict) and "error" in result and "stats" not in result:
        return result  # nothing new to snapshot
    await _calculate_net_worth()
    return result


async def _record(name: str, result=None, *, ok: bool | None = None):
    """Store this run's outcome for /health/jobs and Settings (ENG-5).
    A sync with SimpleFIN not set up isn't a failure: there's nothing to sync."""
    if name == "sync" and isinstance(result, dict) and result.get("error") == NOT_CONFIGURED:
        return result
    async with task_session() as db:
        await record_job(db, name, result, ok=ok)
    return result


async def _run_daily_jobs():
    """Sync, then prices, then the net-worth snapshot, in that order."""
    return {
        "sync": await _record("sync", await _sync_all_accounts()),
        "prices": await _record("prices", await _refresh_all_holding_prices()),
        "net_worth": await _record("net_worth", await _calculate_net_worth()),
    }


async def _daily_jobs_if_due(hour: int | None = None):
    """ENG-4: run the daily jobs once per local day, at or after `hour`
    (DAILY_JOBS_HOUR, default 4) in the household time zone.

    Beat calls this every 15 minutes. The day it last ran is stored in the
    database, so a restart neither skips a day (it catches up on the next
    check, e.g. after the server was off at 4 am) nor runs it twice. The date
    is claimed before the jobs start, so a check that comes along while a
    long run is still going doesn't start a second one.
    """
    hour = get_settings().daily_jobs_hour if hour is None else hour
    await _record("scheduler", ok=True)
    async with task_session() as db:  # loads the household time zone first
        now = local_now()
        today = now.date().isoformat()
        if now.hour < hour:
            return {"skipped": True, "date": today}
        claim = await _claim_daily_run(db, today)
    if claim is None:
        return {"skipped": True, "date": today}
    logger.info("Running the daily jobs for %s", today)
    return {"date": today, **await _run_claimed(claim)}


def _parse_claim(value: str | None) -> tuple[str | None, str | None, datetime | None]:
    """The stored "<local date>|<running|done>|<UTC start>"; anything else
    (a bare date from an older build, or nothing) reads as that date, done."""
    parts = (value or "").split("|")
    if len(parts) == 3:
        try:
            return parts[0], parts[1], datetime.fromisoformat(parts[2])
        except ValueError:
            pass
    return (parts[0] or None), ("done" if parts[0] else None), None


async def _claim_daily_run(db: AsyncSession, today: str, *, force: bool = False) -> str | None:
    """Claim today's run, atomically: only one of two checks (or a check and a
    manual run) that arrive together gets it. Returns the claim to finish with
    `_run_claimed`, or None when today's run is done (unless `force`, the
    manual run) or another run started less than DAILY_RUN_TIMEOUT ago."""
    old = await _get_setting(db, DAILY_JOBS_LAST_DATE)
    day, state, started = _parse_claim(old)
    now = utcnow()
    running = state == "running" and started is not None and now - started < DAILY_RUN_TIMEOUT
    if running or (day == today and state == "done" and not force):
        return None
    claim = f"{today}|running|{now.isoformat()}"
    if old is None:
        try:
            await db.execute(insert(AppSettings).values(key=DAILY_JOBS_LAST_DATE, value=claim))
            await db.commit()
        except IntegrityError:
            await db.rollback()
            return None  # the other one inserted first
        return claim
    swapped = await db.execute(
        update(AppSettings)
        .where(AppSettings.key == DAILY_JOBS_LAST_DATE, AppSettings.value == old)
        .values(value=claim, updated_at=now)
    )
    await db.commit()
    return claim if swapped.rowcount == 1 else None


async def _run_claimed(claim: str) -> dict:
    """Run the daily jobs, then mark the claimed day done. A run that dies
    before then stays "running" and is retried after DAILY_RUN_TIMEOUT."""
    result = await _run_daily_jobs()
    day = claim.split("|", 1)[0]
    async with task_session() as db:
        await db.execute(
            update(AppSettings)
            .where(AppSettings.key == DAILY_JOBS_LAST_DATE, AppSettings.value == claim)
            .values(value=f"{day}|done|{utcnow().isoformat()}")
        )
        await db.commit()
    return result


async def _run_daily_jobs_now():
    """Settings > Run Scheduled Jobs Now: always runs (counting as today's
    run), unless a run is going right now."""
    async with task_session() as db:
        claim = await _claim_daily_run(db, local_now().date().isoformat(), force=True)
    if claim is None:
        return {"skipped": True, "reason": "the daily jobs are already running"}
    return await _run_claimed(claim)


@celery_app.task
def sync_all_accounts():
    """Sync all accounts from SimpleFIN, then refresh today's net worth."""
    async def run():
        result = await _record("sync", await _sync_all_accounts())
        return await _then_refresh_net_worth(result)
    return asyncio.run(run())


@celery_app.task
def run_daily_jobs():
    """Settings > Run Scheduled Jobs Now: every daily job, in order."""
    return asyncio.run(_run_daily_jobs_now())


@celery_app.task
def run_daily_jobs_if_due():
    """Beat, every 15 minutes: the daily jobs when they're due (ENG-4)."""
    return asyncio.run(_daily_jobs_if_due())


@celery_app.task
def calculate_net_worth():
    """Calculate and save current net worth."""
    async def run():
        return await _record("net_worth", await _calculate_net_worth())
    return asyncio.run(run())


@celery_app.task
def snapshot_daily_balances():
    """Snapshot one balance per active account for today."""
    return asyncio.run(_snapshot_daily_balances())


@celery_app.task
def refresh_all_holding_prices():
    """Refresh prices for all holdings, then today's net worth."""
    async def run():
        result = await _record("prices", await _refresh_all_holding_prices())
        return await _then_refresh_net_worth(result)
    return asyncio.run(run())
