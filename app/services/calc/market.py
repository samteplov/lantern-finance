"""Dashboard market index changes (Yahoo, cached and time-limited).

Part of CalculationService (app/services/calculations.py), ROADMAP ENG-9.
"""
import asyncio
import math
from datetime import date, timedelta
from decimal import Decimal

from app.services import ttl_cache
from app.timeutils import local_today
from app.timing import timed


class MarketMixin:
    # Dashboard index lookups (ROADMAP P0-5): three sequential, uncached Yahoo
    # calls took 1.5-6 s per load and hung when Yahoo throttled. Now they run in
    # parallel with a time limit, and each index's closes are cached and shared
    # by every change window.
    MARKET_INDICES = [("^GSPC", "S&P 500"), ("^IXIC", "Nasdaq"), ("^DJI", "Dow Jones")]
    MARKET_HISTORY_DAYS = 30  # covers the longest window (14 d) plus the 10-day margin
    MARKET_CACHE_SECONDS = 15 * 60
    MARKET_FAILURE_CACHE_SECONDS = 2 * 60
    MARKET_FETCH_TIMEOUT_SECONDS = 8

    @staticmethod
    def _index_closes_sync(symbol: str, start: date, end: date) -> list[tuple[date, Decimal]] | None:
        import yfinance as yf

        with timed("yahoo.history", symbol):
            history = yf.Ticker(symbol).history(
                start=start.isoformat(), end=end.isoformat(), interval="1d"
            )
        if history is None or history.empty:
            return None
        closes: list[tuple[date, Decimal]] = []
        for idx, row in history.iterrows():
            close = row.get("Close")
            if close is None or math.isnan(float(close)):
                continue
            row_date = idx.date() if hasattr(idx, "date") else idx
            closes.append((row_date, Decimal(str(float(close)))))
        closes.sort(key=lambda item: item[0])
        return closes or None

    async def _index_closes(self, symbol: str, today: date) -> list[tuple[date, Decimal]] | None:
        start = today - timedelta(days=self.MARKET_HISTORY_DAYS)
        end = today + timedelta(days=1)

        async def fetch():
            return await asyncio.wait_for(
                asyncio.to_thread(self._index_closes_sync, symbol, start, end),
                timeout=self.MARKET_FETCH_TIMEOUT_SECONDS,
            )

        try:
            return await ttl_cache.cached(
                ("market-index", symbol, today), fetch,
                ttl=self.MARKET_CACHE_SECONDS, failure_ttl=self.MARKET_FAILURE_CACHE_SECONDS,
            )
        except Exception:
            return None

    async def get_market_index_changes(self, window_days: int) -> dict:
        """Get index changes for major U.S. indices over a calendar-day window."""
        today = local_today()
        all_closes = await asyncio.gather(
            *(self._index_closes(symbol, today) for symbol, _ in self.MARKET_INDICES)
        )

        results = []
        for (symbol, label), closes in zip(self.MARKET_INDICES, all_closes):
            if not closes:
                results.append({"symbol": symbol, "label": label, "available": False})
                continue

            latest_date, latest_close = closes[-1]
            baseline_target = latest_date - timedelta(days=window_days)
            baseline_candidates = [item for item in closes if item[0] <= baseline_target]
            baseline_close = baseline_candidates[-1][1] if baseline_candidates else closes[0][1]

            change = latest_close - baseline_close
            change_pct = (
                (change / baseline_close * 100)
                if baseline_close != 0
                else Decimal("0")
            )
            results.append(
                {
                    "symbol": symbol,
                    "label": label,
                    "available": True,
                    "latest": latest_close,
                    "change": change,
                    "change_pct": change_pct,
                    "as_of_date": latest_date.isoformat(),
                    "sparkline": [float(close) for row_date, close in closes if row_date >= baseline_target],
                }
            )

        return {"available": True, "indices": results}
