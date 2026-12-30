"""UTC "now" as the naive datetime every DateTime column stores (ROADMAP ENG-15).

datetime.utcnow() is deprecated since Python 3.12. Its documented replacement,
datetime.now(timezone.utc), returns an *aware* datetime, but every DateTime
column here is timezone-naive UTC: mixing the two raises TypeError when compared
with stored values ("can't compare offset-naive and offset-aware datetimes"),
and asyncpg rejects aware values for TIMESTAMP WITHOUT TIME ZONE columns.

utcnow() returns exactly what datetime.utcnow() did, so stored values,
comparisons and totals are unchanged. Use it everywhere instead of
datetime.utcnow(); pytest turns any new datetime.utcnow() call into an error.
"""
from datetime import datetime, timezone


def utcnow() -> datetime:
    """The current UTC time as a naive datetime, like the deprecated datetime.utcnow()."""
    # `datetime` is looked up at call time, so tests that freeze the clock by
    # patching app.timeutils.datetime also freeze this.
    return datetime.now(timezone.utc).replace(tzinfo=None)


# --- The household's time zone (ROADMAP C-9) ---------------------------------
#
# "Today" and the date of a bank timestamp depend on where the user lives, not
# on the server's clock (containers run in UTC, so evening activity in the US
# was dated a day ahead). The zone is the `app_timezone` AppSettings key, chosen
# on the Settings page. Until it is set, _app_tz is None and every helper below
# behaves exactly like the date.today() / datetime.fromtimestamp() calls it
# replaced (the process's local time), so nothing moves on upgrade.
#
# The web process loads it at startup and whenever it is saved; each Celery task
# loads it when it opens its session (app.app_timezone.load_app_timezone).

from datetime import date  # noqa: E402
from functools import lru_cache  # noqa: E402
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError, available_timezones  # noqa: E402

APP_TIMEZONE_SETTING = "app_timezone"
_app_tz: ZoneInfo | None = None


@lru_cache(maxsize=1)
def known_timezones() -> frozenset[str]:
    return frozenset(available_timezones())  # scans the tzdata files; once per process


def valid_timezone(name: str | None) -> ZoneInfo | None:
    """The ZoneInfo for an IANA name, or None if it is empty or unknown."""
    name = (name or "").strip()
    if not name or name not in known_timezones():
        return None
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError):
        return None


def set_app_timezone(name: str | None) -> None:
    """Use this zone for local_today() and friends; empty or unknown resets to the default."""
    global _app_tz
    _app_tz = valid_timezone(name)


def app_timezone_name() -> str | None:
    return _app_tz.key if _app_tz else None


def local_now() -> datetime:
    """The household's wall-clock time, naive."""
    if _app_tz is None:
        return datetime.now()
    return datetime.now(timezone.utc).astimezone(_app_tz).replace(tzinfo=None)


def local_today() -> date:
    """Today's date where the household lives. Use instead of date.today()."""
    return local_now().date()


def local_from_timestamp(timestamp: float) -> datetime:
    """A bank (SimpleFIN) epoch timestamp as the household's naive wall-clock time.

    A timestamp at exactly 00:00 UTC carries a date, not a moment (many banks
    post date-only), so it keeps its UTC date instead of sliding to the evening
    before in a US zone.
    """
    if _app_tz is None:
        return datetime.fromtimestamp(timestamp)
    utc = datetime.fromtimestamp(timestamp, timezone.utc)
    if int(timestamp) % 86400 == 0:
        return utc.replace(tzinfo=None)
    return utc.astimezone(_app_tz).replace(tzinfo=None)


def utc_to_local_date(value: datetime | None) -> date | None:
    """The household's date of a stored naive-UTC DateTime (e.g. last_synced_at)."""
    if value is None:
        return None
    aware = value.replace(tzinfo=timezone.utc)
    # Unset: the server's local date, the same clock local_today() uses then.
    return (aware.astimezone() if _app_tz is None else aware.astimezone(_app_tz)).date()


def _ago(seconds: float) -> str:
    if seconds < 60:
        return "just now"
    for size, unit in ((86400, "day"), (3600, "hour"), (60, "minute")):
        if seconds >= size:
            count = int(seconds // size)
            return f"{count} {unit}{'s' if count != 1 else ''} ago"
    return "just now"  # pragma: no cover


def describe_utc_time(value: "datetime | str | None") -> str | None:
    """A stored naive-UTC time (or its ISO string) as the household's local
    time plus how long ago, e.g. "Dec 27, 3:04 PM (2 hours ago)" (UI-36).

    Unparseable values come back as they were, so a hand-edited setting still shows.
    """
    if value is None or value == "":
        return None
    if isinstance(value, str):
        try:
            parsed = datetime.fromisoformat(value)
        except ValueError:
            return value
    else:
        parsed = value
    if parsed.tzinfo is not None:
        parsed = parsed.astimezone(timezone.utc).replace(tzinfo=None)
    aware = parsed.replace(tzinfo=timezone.utc)
    local = aware.astimezone() if _app_tz is None else aware.astimezone(_app_tz)
    now_local = local_now()
    hour = local.strftime("%I").lstrip("0") or "12"
    stamp = f"{local:%b} {local.day}"
    if local.year != now_local.year:
        stamp += f", {local.year}"
    stamp += f", {hour}:{local:%M} {local:%p}"
    elapsed = (datetime.now(timezone.utc) - aware).total_seconds()
    return f"{stamp} ({_ago(max(elapsed, 0))})"
