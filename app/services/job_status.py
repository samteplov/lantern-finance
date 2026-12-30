"""When each background job last succeeded or failed (ROADMAP ENG-5).

Each run is stored as JSON in AppSettings under ``job_status:<name>``, so it
survives restarts and is shared by the web app and the worker. /health/jobs
and the Settings "System status" card read it. A job is stale when its last
success is older than its limit (about twice how often it should run).
"""
import json
import logging
from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.models import AppSettings
from app.services.simplefin import redact_secrets
from app.timeutils import utcnow

logger = logging.getLogger(__name__)

PREFIX = "job_status:"
LABELS = {
    "scheduler": "Scheduler",
    "sync": "Bank sync",
    "prices": "Price refresh",
    "net_worth": "Net-worth snapshot",
}


def max_age(name: str) -> timedelta:
    if name == "scheduler":
        return timedelta(hours=1)  # it checks every 15 minutes
    if name == "sync":
        interval = get_settings().sync_interval_hours
        # 0 or 24+ means the daily run is the only sync (tasks.beat_schedule).
        return timedelta(hours=2 * (interval if 0 < interval < 24 else 24))
    return timedelta(hours=48)  # daily jobs


def succeeded(result) -> bool:
    """A sync that imported some accounts while others failed still ran: its
    data is current for the accounts that worked (they show their own errors).
    One where every account failed didn't."""
    if not (isinstance(result, dict) and "error" in result):
        return True
    stats = result.get("stats")
    if not isinstance(stats, dict):
        return False
    worked = stats.get("accounts_created", 0) + stats.get("accounts_updated", 0)
    return not (stats.get("accounts_failed", 0) and not worked)


async def record_job(db: AsyncSession, name: str, result=None, *, ok: bool | None = None) -> None:
    """Record one run. Never raises: losing a status write mustn't fail the job."""
    ok = succeeded(result) if ok is None else ok
    try:
        await db.rollback()
        key = PREFIX + name
        row = (await db.execute(select(AppSettings).where(AppSettings.key == key))).scalar_one_or_none()
        state = _parse(row.value if row else None)
        now = utcnow().isoformat()
        if ok:
            state["last_success"] = now
        else:
            state["last_failure"] = now
            error = result.get("error") if isinstance(result, dict) else None
            state["last_error"] = redact_secrets(str(error or "failed"))[:500]
        value = json.dumps(state)
        if row:
            row.value = value
        else:
            db.add(AppSettings(key=key, value=value))
        await db.commit()
    except Exception as exc:  # pragma: no cover - logged, never fatal
        try:
            await db.rollback()
        except Exception:
            pass
        logger.error("Could not record job status for %s: %s", name, redact_secrets(str(exc)))


def _parse(value):
    try:
        state = json.loads(value) if value else {}
        return state if isinstance(state, dict) else {}
    except ValueError:
        return {}


def _when(value):
    try:
        return datetime.fromisoformat(value) if value else None
    except (TypeError, ValueError):
        return None


@dataclass
class JobStatus:
    name: str
    label: str
    last_success: datetime | None
    last_failure: datetime | None
    last_error: str | None
    max_age: timedelta
    stale: bool
    applicable: bool = True  # sync without SimpleFIN set up: nothing to run

    @property
    def failing(self) -> bool:
        """The latest run failed (a success since then clears it)."""
        return bool(self.last_failure and (not self.last_success or self.last_failure > self.last_success))


async def load_statuses(db: AsyncSession, now: datetime | None = None) -> list[JobStatus]:
    now = now or utcnow()
    sync_configured = (await db.execute(
        select(AppSettings.key).where(AppSettings.key == "simplefin_access_url"))).scalar() is not None
    rows = (await db.execute(select(AppSettings).where(AppSettings.key.like(PREFIX + "%")))).scalars()
    stored = {row.key[len(PREFIX):]: _parse(row.value) for row in rows}
    out = []
    for name, label in LABELS.items():
        state = stored.get(name, {})
        success = _when(state.get("last_success"))
        limit = max_age(name)
        applicable = name != "sync" or sync_configured
        out.append(JobStatus(
            name=name, label=label, last_success=success,
            last_failure=_when(state.get("last_failure")), last_error=state.get("last_error"),
            max_age=limit, stale=applicable and (success is None or now - success > limit),
            applicable=applicable,
        ))
    return out


def health_payload(statuses: list[JobStatus], now: datetime | None = None) -> tuple[bool, dict]:
    """For /health/jobs: ages and states only, never error text (it's public)."""
    now = now or utcnow()
    jobs = {
        s.name: {
            "ok": not s.stale,
            "last_success_age_hours": round((now - s.last_success).total_seconds() / 3600, 2) if s.last_success else None,
            "max_age_hours": s.max_age.total_seconds() / 3600,
            "latest_run_failed": s.failing,
            "applicable": s.applicable,
        }
        for s in statuses
    }
    healthy = all(job["ok"] for job in jobs.values())
    return healthy, {"status": "healthy" if healthy else "stale", "jobs": jobs}
