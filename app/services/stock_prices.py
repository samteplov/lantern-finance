import asyncio
import csv
import io
import logging
import re
from datetime import datetime, date, timedelta
from decimal import Decimal
from concurrent.futures import ThreadPoolExecutor
import httpx
import yfinance as yf
from sqlalchemy import select, func
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession
from app.timing import timed
from app.models import Holding, TspFundPrice, AppSettings
from app.money import finite_positive
from app.services import ttl_cache
from app.timeutils import utcnow

# TSP share prices are tens of dollars; anything at or above this is a parse error,
# and TspFundPrice.price is Numeric(14, 6).
_MAX_TSP_PRICE = Decimal("100000")


def _parse_tsp_price(raw: str) -> Decimal | None:
    """A finite, positive, plausible TSP price, else None.

    Decimal() accepts "NaN" and "Infinity"; once stored in TspFundPrice and
    holding.last_price, a NaN makes market_value NaN on every page that sums
    holdings (ROADMAP B-17).
    """
    price = finite_positive(raw.strip().replace("$", "").replace(",", ""))
    if price is None or price >= _MAX_TSP_PRICE:
        return None
    return price

logger = logging.getLogger(__name__)

# One pool for blocking yfinance calls, shared by every service instance. Each
# instance used to create its own 4-thread pool and never shut it down (PERF-5).
_EXECUTOR = ThreadPoolExecutor(max_workers=8, thread_name_prefix="prices")


class StockPriceService:
    TSP_PRICE_CSV_URL = "https://api.dailytsp.com/close?csv=true"
    # The CSV changes once per business day. Pages reuse a download for an hour,
    # and after a failure wait 5 minutes before trying again (ROADMAP PERF-8).
    TSP_CSV_CACHE_SECONDS = 60 * 60
    TSP_CSV_FAILURE_CACHE_SECONDS = 5 * 60
    TSP_TIMEOUT_SECONDS = 15.0
    # Parallel Yahoo lookups in a refresh; below _EXECUTOR's 8 threads, and
    # few enough not to look like a burst to Yahoo's rate limiter.
    MAX_CONCURRENT_FETCHES = 4
    # Skip the download for latest prices when the last one is this recent.
    TSP_REFRESH_INTERVAL = timedelta(hours=6)
    # Investments-page price history per ticker.
    HISTORY_CACHE_SECONDS = 60 * 60
    HISTORY_FAILURE_CACHE_SECONDS = 5 * 60
    TSP_HEADER_TO_CODE = {
        "gfund": "G",
        "ffund": "F",
        "cfund": "C",
        "sfund": "S",
        "ifund": "I",
        "lincome": "LINCOME",
        "lincomefund": "LINCOME",
        "l2025": "L2025",
        "l2030": "L2030",
        "l2035": "L2035",
        "l2040": "L2040",
        "l2045": "L2045",
        "l2050": "L2050",
        "l2055": "L2055",
        "l2060": "L2060",
        "l2065": "L2065",
    }
    TSP_CODE_TO_NAME = {
        "G": "TSP G Fund",
        "F": "TSP F Fund",
        "C": "TSP C Fund",
        "S": "TSP S Fund",
        "I": "TSP I Fund",
        "LINCOME": "TSP L Income Fund",
        "L2025": "TSP L 2025 Fund",
        "L2030": "TSP L 2030 Fund",
        "L2035": "TSP L 2035 Fund",
        "L2040": "TSP L 2040 Fund",
        "L2045": "TSP L 2045 Fund",
        "L2050": "TSP L 2050 Fund",
        "L2055": "TSP L 2055 Fund",
        "L2060": "TSP L 2060 Fund",
        "L2065": "TSP L 2065 Fund",
    }

    def __init__(self, db: AsyncSession):
        self.db = db
        self._executor = _EXECUTOR
        self._tsp_latest_prices: dict[str, Decimal] | None = None

    @staticmethod
    def _fetch_price_sync(ticker: str) -> dict | None:
        """Fetch stock price synchronously (yfinance is not async)."""
        try:
            with timed("yahoo.price", ticker):
                stock = yf.Ticker(ticker)
                info = stock.info

            price = finite_positive(info.get("currentPrice")) or finite_positive(
                info.get("regularMarketPrice")
            )
            return {
                "ticker": ticker.upper(),
                "name": info.get("shortName") or info.get("longName"),
                "price": float(price) if price is not None else None,
                "previous_close": info.get("previousClose"),
                "currency": info.get("currency", "USD"),
            }
        except Exception as e:
            logger.error("Error fetching price for %s: %s", ticker, e)
            return None

    async def fetch_price(self, ticker: str) -> dict | None:
        """Fetch current price for a ticker."""
        loop = asyncio.get_event_loop()
        result = await loop.run_in_executor(
            self._executor,
            self._fetch_price_sync,
            ticker
        )
        return result

    @staticmethod
    def normalize_tsp_symbol(symbol: str) -> str:
        normalized = re.sub(r"[^A-Za-z0-9]", "", symbol.upper())
        alias_map = {
            "GFUND": "G",
            "FFUND": "F",
            "CFUND": "C",
            "SFUND": "S",
            "IFUND": "I",
            "LINCOMEFUND": "LINCOME",
            "LINCOME": "LINCOME",
        }

        if normalized in alias_map:
            return alias_map[normalized]

        l_fund_match = re.fullmatch(r"L(\d{4})FUND?", normalized)
        if l_fund_match:
            return f"L{l_fund_match.group(1)}"

        # Accept direct codes too (G/F/C/S/I/Lxxxx)
        return normalized

    @staticmethod
    def is_valid_tsp_symbol(symbol: str) -> bool:
        if symbol in {"G", "F", "C", "S", "I", "LINCOME"}:
            return True
        return re.fullmatch(r"L\d{4}", symbol) is not None

    @staticmethod
    def _normalize_header(header: str) -> str:
        return re.sub(r"[^a-z0-9]", "", header.lower())

    async def _get_setting(self, key: str) -> str | None:
        result = await self.db.execute(select(AppSettings).where(AppSettings.key == key))
        setting = result.scalar_one_or_none()
        return setting.value if setting else None

    async def _set_setting(self, key: str, value: str) -> None:
        result = await self.db.execute(select(AppSettings).where(AppSettings.key == key))
        setting = result.scalar_one_or_none()
        if setting:
            setting.value = value
        else:
            self.db.add(AppSettings(key=key, value=value))

    async def _load_latest_tsp_prices_from_db(self) -> dict[str, Decimal]:
        latest_date_result = await self.db.execute(select(func.max(TspFundPrice.date)))
        latest_date = latest_date_result.scalar_one_or_none()
        if latest_date is None:
            return {}

        rows = await self.db.execute(
            select(TspFundPrice).where(TspFundPrice.date == latest_date)
        )
        return {row.fund_code: row.price for row in rows.scalars().all()}

    async def _latest_tsp_price_date(self):
        result = await self.db.execute(select(func.max(TspFundPrice.date)))
        return result.scalar_one_or_none()

    def _parse_tsp_latest_row(self, csv_text: str) -> tuple[datetime.date, dict[str, Decimal]] | None:
        reader = csv.DictReader(io.StringIO(csv_text))
        latest_match: tuple[datetime.date, dict[str, Decimal]] | None = None
        for row in reader:
            if not row:
                continue

            date_raw = (row.get("Date") or row.get("date") or "").strip()
            if not date_raw:
                continue

            price_date = None
            for fmt in ("%m/%d/%Y", "%Y-%m-%d", "%m/%d/%y"):
                try:
                    price_date = datetime.strptime(date_raw, fmt).date()
                    break
                except ValueError:
                    continue
            if price_date is None:
                continue

            prices: dict[str, Decimal] = {}
            for column, raw in row.items():
                if raw is None:
                    continue
                code = self.TSP_HEADER_TO_CODE.get(self._normalize_header(column))
                if not code:
                    continue
                price = _parse_tsp_price(raw)
                if price is not None:
                    prices[code] = price

            # Keep the newest-dated row that has usable prices, whatever order the
            # CSV is in (taking the last row picked an old date in a newest-first file).
            if prices and (latest_match is None or price_date >= latest_match[0]):
                latest_match = (price_date, prices)

        return latest_match

    async def _tsp_csv_text(self, *, fresh: bool = False) -> str:
        """The DailyTSP CSV, downloaded at most once per cache window.

        Raises when the download fails, including a recent failure still in the
        cache: callers fall back to stored prices. ``fresh`` skips the cache.
        """
        key = ("tsp-csv", self.TSP_PRICE_CSV_URL)
        if fresh:
            ttl_cache.invalidate(key)
        async def download():
            with timed("tsp.csv"):
                async with httpx.AsyncClient(timeout=self.TSP_TIMEOUT_SECONDS) as client:
                    response = await client.get(self.TSP_PRICE_CSV_URL)
            response.raise_for_status()
            return response.text

        text = await ttl_cache.cached(
            key, download,
            ttl=self.TSP_CSV_CACHE_SECONDS, failure_ttl=self.TSP_CSV_FAILURE_CACHE_SECONDS,
        )
        if text is None:
            raise httpx.HTTPError("TSP price download failed recently; retrying later")
        return text

    async def _refresh_tsp_prices_if_needed(self, force: bool = False) -> dict[str, Decimal]:
        # Skip the download when the last one was recent. This used to also
        # require stored prices dated today, but DailyTSP publishes the previous
        # business day's close, so it never matched and every call downloaded
        # (ROADMAP PERF-8).
        last_fetch_raw = await self._get_setting("tsp_prices_last_fetch")
        cached_latest_date = await self._latest_tsp_price_date()
        if not force and last_fetch_raw and cached_latest_date:
            try:
                last_fetch_dt = datetime.fromisoformat(last_fetch_raw)
            except ValueError:
                last_fetch_dt = None
            if last_fetch_dt and utcnow() - last_fetch_dt < self.TSP_REFRESH_INTERVAL:
                return await self._load_latest_tsp_prices_from_db()

        parsed = self._parse_tsp_latest_row(await self._tsp_csv_text(fresh=force))
        if not parsed:
            return await self._load_latest_tsp_prices_from_db()

        price_date, prices = parsed
        for fund_code, price in prices.items():
            stmt = insert(TspFundPrice).values(
                date=price_date,
                fund_code=fund_code,
                price=price,
            )
            stmt = stmt.on_conflict_do_update(
                constraint="uq_tsp_fund_date",
                set_={"price": price},
            )
            await self.db.execute(stmt)

        await self._set_setting("tsp_prices_last_fetch", utcnow().isoformat())

        return prices

    async def get_tsp_latest_prices(self) -> dict[str, Decimal]:
        if self._tsp_latest_prices is not None:
            return self._tsp_latest_prices

        try:
            prices = await self._refresh_tsp_prices_if_needed()
        except Exception as e:
            logger.warning("TSP price refresh failed, falling back to DB: %s", e)
            prices = await self._load_latest_tsp_prices_from_db()

        self._tsp_latest_prices = prices
        return prices

    async def fetch_price_for_source(self, ticker: str, price_source: str = "yfinance") -> dict | None:
        source = (price_source or "yfinance").lower()
        if source == "tsp":
            symbol = self.normalize_tsp_symbol(ticker)
            prices = await self.get_tsp_latest_prices()
            price = prices.get(symbol)
            if price is None:
                return None
            return {
                "ticker": symbol,
                "name": self.TSP_CODE_TO_NAME.get(symbol, f"TSP {symbol}"),
                "price": price,
                "currency": "USD",
            }

        return await self.fetch_price(ticker)

    async def update_holding_price(self, holding_id: str) -> Holding | None:
        """Update price for a specific holding."""
        import uuid

        result = await self.db.execute(
            select(Holding).where(Holding.id == uuid.UUID(holding_id))
        )
        holding = result.scalar_one_or_none()

        if not holding:
            return None

        price_data = await self.fetch_price_for_source(holding.ticker, holding.price_source)

        if price_data and price_data.get("price"):
            holding.last_price = Decimal(str(price_data["price"]))
            holding.last_price_updated = utcnow()
            if price_data.get("name") and not holding.name:
                holding.name = price_data["name"]

            await self.db.commit()

        return holding

    async def update_all_holdings(
        self,
        account_id: str | None = None,
        force_tsp_refresh: bool = False,
    ) -> int:
        """Update prices for all holdings, optionally filtered by account."""
        import uuid

        query = select(Holding)
        if account_id:
            query = query.where(Holding.account_id == uuid.UUID(account_id))

        result = await self.db.execute(query)
        holdings = result.scalars().all()

        updated = 0

        # PERF-3: fetch each Yahoo ticker once (VTI held in three accounts is
        # one request), several at a time, instead of one holding after another.
        tickers = sorted({
            holding.ticker.upper()
            for holding in holdings
            if (holding.price_source or "yfinance").lower() != "tsp" and holding.ticker
        })
        limit = asyncio.Semaphore(self.MAX_CONCURRENT_FETCHES)

        async def fetch(ticker):
            async with limit:
                return ticker, await self.fetch_price(ticker)

        yahoo_prices = dict(await asyncio.gather(*(fetch(t) for t in tickers)))

        tsp_prices: dict[str, Decimal] | None = None
        for holding in holdings:
            source = (holding.price_source or "yfinance").lower()
            if source == "tsp":
                if tsp_prices is None:
                    if force_tsp_refresh:
                        # Called directly (bypassing get_tsp_latest_prices'
                        # fallback): a DailyTSP outage must not abort the
                        # refresh for every non-TSP holding too.
                        try:
                            tsp_prices = await self._refresh_tsp_prices_if_needed(force=True)
                        except Exception as e:
                            logger.warning("TSP price refresh failed, falling back to DB: %s", e)
                            tsp_prices = await self._load_latest_tsp_prices_from_db()
                    else:
                        tsp_prices = await self.get_tsp_latest_prices()
                symbol = self.normalize_tsp_symbol(holding.ticker)
                price = tsp_prices.get(symbol)
                if price is not None:
                    holding.last_price = price
                    holding.last_price_updated = utcnow()
                    if not holding.name:
                        holding.name = self.TSP_CODE_TO_NAME.get(symbol, f"TSP {symbol}")
                    updated += 1
                continue

            price_data = yahoo_prices.get((holding.ticker or "").upper())
            if price_data and price_data.get("price"):
                holding.last_price = Decimal(str(price_data["price"]))
                holding.last_price_updated = utcnow()
                if price_data.get("name") and not holding.name:
                    holding.name = price_data["name"]
                updated += 1

        await self.db.commit()
        return updated

    async def validate_ticker(self, ticker: str, price_source: str = "yfinance") -> dict | None:
        """Validate a ticker symbol and return basic info."""
        return await self.fetch_price_for_source(ticker, price_source)

    @staticmethod
    def _window_days(window: str) -> int:
        mapping = {
            "1d": 1,
            "7d": 7,
            "1m": 30,
            "3m": 90,
            "6m": 180,
            "1y": 365,
        }
        return mapping.get(window, 7)

    @staticmethod
    def _compute_change_from_series(
        points: list[tuple[date, Decimal]],
        window_days: int,
    ) -> dict | None:
        if not points:
            return None
        points = sorted(points, key=lambda x: x[0])
        end_date, latest_price = points[-1]
        # Decimal accepts NaN/Infinity from provider data without raising.
        # Treat these endpoints as unavailable before arithmetic or comparisons.
        if not latest_price.is_finite() or latest_price == 0:
            return None

        target_date = end_date - timedelta(days=window_days)
        baseline_date = None
        baseline_price = None
        for d, p in points:
            if d <= target_date:
                baseline_date = d
                baseline_price = p
            else:
                break

        if baseline_price is None:
            baseline_date, baseline_price = points[0]
        if not baseline_price.is_finite() or baseline_price == 0:
            return None

        change = latest_price - baseline_price
        change_pct = (change / baseline_price) * Decimal("100")
        return {
            "start_date": baseline_date,
            "end_date": end_date,
            "start_price": baseline_price,
            "end_price": latest_price,
            "change": change,
            "change_pct": change_pct,
        }

    @staticmethod
    def _fetch_yfinance_history_sync(ticker: str) -> list[tuple[date, Decimal]]:
        try:
            stock = yf.Ticker(ticker)
            hist = stock.history(period="1y", interval="1d")
            if hist.empty:
                return []
            points: list[tuple[date, Decimal]] = []
            for idx, row in hist.iterrows():
                close = row.get("Close")
                if close is None:
                    continue
                try:
                    price = Decimal(str(float(close)))
                except Exception:
                    continue
                points.append((idx.date(), price))
            return points
        except Exception:
            return []

    async def _fetch_yfinance_history(self, ticker: str) -> list[tuple[date, Decimal]]:
        async def fetch():
            loop = asyncio.get_running_loop()
            return await loop.run_in_executor(self._executor, self._fetch_yfinance_history_sync, ticker)

        points = await ttl_cache.cached(
            ("yfinance-history-1y", ticker.upper()), fetch,
            ttl=self.HISTORY_CACHE_SECONDS, failure_ttl=self.HISTORY_FAILURE_CACHE_SECONDS,
            is_failure=lambda value: not value,
        )
        return points or []

    async def get_tsp_history(self) -> dict[str, list[tuple[date, Decimal]]]:
        try:
            text = await self._tsp_csv_text()
        except httpx.HTTPError as e:
            logger.error("Failed to fetch TSP price history: %s", e)
            return {}
        return self._parse_tsp_history(text)

    def _parse_tsp_history(self, text: str) -> dict[str, list[tuple[date, Decimal]]]:
        reader = csv.DictReader(io.StringIO(text))
        history: dict[str, list[tuple[date, Decimal]]] = {}
        for row in reader:
            if not row:
                continue
            date_raw = (row.get("Date") or row.get("date") or "").strip()
            if not date_raw:
                continue
            row_date = None
            for fmt in ("%m/%d/%Y", "%Y-%m-%d", "%m/%d/%y"):
                try:
                    row_date = datetime.strptime(date_raw, fmt).date()
                    break
                except ValueError:
                    continue
            if row_date is None:
                continue

            for column, raw in row.items():
                if raw is None:
                    continue
                code = self.TSP_HEADER_TO_CODE.get(self._normalize_header(column))
                if not code:
                    continue
                price = _parse_tsp_price(raw)
                if price is not None:
                    history.setdefault(code, []).append((row_date, price))

        return history

    async def get_holding_performance(
        self,
        ticker: str,
        price_source: str,
        window: str,
        tsp_history_cache: dict[str, list[tuple[date, Decimal]]] | None = None,
    ) -> dict | None:
        days = self._window_days(window)
        source = (price_source or "yfinance").lower()
        if source == "tsp":
            symbol = self.normalize_tsp_symbol(ticker)
            # `is None`, not `or`: an empty dict means the download failed, and
            # retrying it once per TSP holding multiplied an outage (PERF-8).
            history = tsp_history_cache if tsp_history_cache is not None else await self.get_tsp_history()
            series = history.get(symbol, [])
            return self._compute_change_from_series(series, days)

        series = await self._fetch_yfinance_history(ticker)
        return self._compute_change_from_series(series, days)
