"""Parse the ``period=YYYY-MM`` query parameter used by budgets and reports."""
from datetime import date
from app.timeutils import local_today

# date() accepts years 1-9999; pages also build the following month, so 9999-12
# would need year 10000. Nothing real falls outside these bounds.
MIN_YEAR = 1900
MAX_YEAR = 9998


def parse_period(period: str | None, today: date | None = None) -> tuple[int, int]:
    """Return ``(year, month)`` from ``"YYYY-MM"``, or today's month when it's
    missing, malformed or out of range (ROADMAP B-18: ``period=0-1`` or
    ``period=10000-1`` used to reach ``date()`` and return a 500)."""
    today = today or local_today()
    if not period:
        return today.year, today.month
    try:
        raw_year, raw_month = period.split("-", 1)
        year, month = int(raw_year), int(raw_month)
    except (ValueError, TypeError):
        return today.year, today.month
    if not (MIN_YEAR <= year <= MAX_YEAR and 1 <= month <= 12):
        return today.year, today.month
    return year, month


def shift_month(year: int, month: int, delta: int) -> tuple[int, int]:
    index = year * 12 + (month - 1) + delta
    return index // 12, index % 12 + 1


def month_nav(year: int, month: int, base_url: str, *, keep: dict | None = None,
              today: date | None = None, allow_future: bool = False) -> dict:
    """What ``partials/month_nav.html`` needs: the shown month, and links to the
    month before, after and today's, keeping ``keep``'s query parameters
    (ROADMAP UI-40). Future months are offered only with ``allow_future``."""
    from urllib.parse import urlencode

    today = today or local_today()
    current = (today.year, today.month)
    shown = (year, month)

    def value(ym: tuple[int, int]) -> str:
        return f"{ym[0]:04d}-{ym[1]:02d}"

    def url(ym: tuple[int, int] | None) -> str | None:
        if ym is None:
            return None
        params = {k: v for k, v in (keep or {}).items() if v not in (None, "")}
        params["period"] = value(ym)
        return f"{base_url}?{urlencode(params)}"

    prev = shift_month(year, month, -1)
    nxt = shift_month(year, month, 1)
    if prev[0] < MIN_YEAR:
        prev = None
    if nxt[0] > MAX_YEAR or (not allow_future and nxt > current):
        nxt = None
    return {
        "value": value(shown),
        "label": date(year, month, 1).strftime("%B %Y"),
        "prev_url": url(prev),
        "next_url": url(nxt),
        "current_url": url(current),
        "is_current": shown == current,
        "min": f"{MIN_YEAR:04d}-01",
        "max": f"{MAX_YEAR:04d}-12" if allow_future else value(current),
        "base_url": base_url,
        "keep": {k: v for k, v in (keep or {}).items() if v not in (None, "")},
    }
