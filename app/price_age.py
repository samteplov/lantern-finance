"""When a holding's price counts as stale (ROADMAP ENG-11).

A price that hasn't refreshed in STALE_PRICE_HOURS is shown with a "stale"
badge next to it, and counted on the Investments page's data-quality card.
Prices refresh daily, so two days without one means refreshes are failing
(or the ticker stopped being quoted).
"""
from datetime import datetime, timedelta

from app.timeutils import utcnow

STALE_PRICE_HOURS = 48


def price_is_stale(updated: datetime | None, now: datetime | None = None) -> bool:
    """True when a stored (naive-UTC) price time is older than the limit.
    No time at all isn't "stale": that holding has no fetched price."""
    if updated is None:
        return False
    return (now or utcnow()) - updated > timedelta(hours=STALE_PRICE_HOURS)
