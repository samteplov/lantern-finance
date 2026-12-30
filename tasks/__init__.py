from celery import Celery
from app.config import get_settings, validate_settings
from app.logging_config import configure_logging

settings = get_settings()
# Configure logging first so validate_settings' warnings are formatted.
configure_logging(settings.log_level)
validate_settings(settings)

def beat_schedule(settings) -> dict:
    """ENG-4. Beat's intervals count from when the worker starts, so every
    restart reset them, and restarts less than a day apart could skip the daily
    jobs. Now one entry checks every 15 minutes and the task decides, from the
    date it last ran (stored in the database) and the household's local time,
    whether today's sync -> prices -> snapshot is due (DAILY_JOBS_HOUR).

    SYNC_INTERVAL_HOURS under 24 adds the extra syncs through the day, as
    before (each one refreshes today's net worth when it finishes)."""
    schedule = {
        "daily-jobs-check": {
            "task": "tasks.sync_tasks.run_daily_jobs_if_due",
            "schedule": 15 * 60,
        },
    }
    if 0 < settings.sync_interval_hours < 24:
        schedule["sync-accounts-interval"] = {
            "task": "tasks.sync_tasks.sync_all_accounts",
            "schedule": 60 * 60 * settings.sync_interval_hours,
        }
    return schedule


celery_app = Celery(
    "finance_tracker",
    broker=settings.redis_url,
    backend=settings.redis_url,
    include=["tasks.sync_tasks"],
)

celery_app.conf.update(
    task_serializer="json",
    accept_content=["json"],
    result_serializer="json",
    timezone="UTC",
    enable_utc=True,
    # Retry the initial broker connection with backoff (handles transient
    # DNS/network hiccups, e.g. right after a host reboot), but give up
    # after a bounded number of attempts so the process exits and the
    # `restart: unless-stopped` policy can cycle the container quickly
    # instead of silently retrying for 30+ minutes.
    broker_connection_retry_on_startup=True,
    broker_connection_retry=True,
    broker_connection_max_retries=10,
    beat_schedule=beat_schedule(settings),
)
