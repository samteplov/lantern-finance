"""External price lookups are cached, parallel and time-limited.

Regressions for ROADMAP P0-5 (dashboard: three sequential, uncached Yahoo calls),
P0-6 and PERF-8 (investments page: the TSP CSV downloaded on every load, a
cache check that never matched because DailyTSP publishes the previous day's
close, and a failed download retried once per TSP holding), and the per-request
thread pools of PERF-5.
"""
import asyncio
import time
from datetime import date, timedelta
from decimal import Decimal
from unittest.mock import AsyncMock

import httpx
import pytest

from app.services import stock_prices, ttl_cache
from app.services.calculations import CalculationService
from app.services.stock_prices import StockPriceService
from app.timeutils import utcnow

TSP_CSV = "Date,G Fund,C Fund\n12/17/2026,19.10,101.50\n12/16/2026,19.09,100.75\n"


# ---------------------------------------------------------------- ttl_cache

async def test_cache_reuses_success_and_remembers_failure_briefly(monkeypatch):
    now = [1000.0]
    monkeypatch.setattr(ttl_cache.time, "monotonic", lambda: now[0])
    calls = []

    async def fetch():
        calls.append(1)
        return None if len(calls) == 1 else "ok"

    assert await ttl_cache.cached("k", fetch, ttl=60, failure_ttl=10) is None
    assert await ttl_cache.cached("k", fetch, ttl=60, failure_ttl=10) is None
    assert len(calls) == 1  # the failure is remembered
    now[0] += 11
    assert await ttl_cache.cached("k", fetch, ttl=60, failure_ttl=10) == "ok"
    now[0] += 59
    assert await ttl_cache.cached("k", fetch, ttl=60, failure_ttl=10) == "ok"
    assert len(calls) == 2
    now[0] += 2
    await ttl_cache.cached("k", fetch, ttl=60, failure_ttl=10)
    assert len(calls) == 3


async def test_cache_remembers_an_exception_as_a_failure():
    calls = []

    async def boom():
        calls.append(1)
        raise RuntimeError("down")

    with pytest.raises(RuntimeError):
        await ttl_cache.cached("e", boom, ttl=60, failure_ttl=60)
    assert await ttl_cache.cached("e", boom, ttl=60, failure_ttl=60) is None
    assert len(calls) == 1


# ---------------------------------------------------------------- dashboard indices (P0-5)

def fake_closes(symbol, start, end):
    base = {"^GSPC": 5000, "^IXIC": 17000, "^DJI": 40000}[symbol]
    return [(end - timedelta(days=d), Decimal(base + (30 - d))) for d in range(30, 0, -1)]


async def test_indices_are_fetched_once_and_shared_by_every_window(monkeypatch):
    calls = []

    def fetch(symbol, start, end):
        calls.append(symbol)
        return fake_closes(symbol, start, end)

    monkeypatch.setattr(CalculationService, "_index_closes_sync", staticmethod(fetch))
    service = CalculationService(None)
    one_day = await service.get_market_index_changes(1)
    two_weeks = await service.get_market_index_changes(14)

    assert sorted(calls) == ["^DJI", "^GSPC", "^IXIC"]
    assert all(idx["available"] for idx in one_day["indices"] + two_weeks["indices"])
    sp_1d = next(i for i in one_day["indices"] if i["symbol"] == "^GSPC")
    sp_14d = next(i for i in two_weeks["indices"] if i["symbol"] == "^GSPC")
    assert sp_1d["change"] == Decimal(1)
    assert sp_14d["change"] == Decimal(14)


async def test_indices_are_fetched_in_parallel(monkeypatch):
    def slow(symbol, start, end):
        time.sleep(0.3)
        return fake_closes(symbol, start, end)

    monkeypatch.setattr(CalculationService, "_index_closes_sync", staticmethod(slow))
    started = time.perf_counter()
    result = await CalculationService(None).get_market_index_changes(1)
    assert time.perf_counter() - started < 0.75  # sequential would be >= 0.9 s
    assert all(idx["available"] for idx in result["indices"])


async def test_a_hanging_index_times_out_and_the_failure_is_remembered(monkeypatch):
    calls = []

    def hang(symbol, start, end):
        calls.append(symbol)
        time.sleep(0.5)
        return fake_closes(symbol, start, end)

    monkeypatch.setattr(CalculationService, "_index_closes_sync", staticmethod(hang))
    monkeypatch.setattr(CalculationService, "MARKET_FETCH_TIMEOUT_SECONDS", 0.05)
    started = time.perf_counter()
    result = await CalculationService(None).get_market_index_changes(1)
    assert time.perf_counter() - started < 0.4
    assert not any(idx["available"] for idx in result["indices"])

    await CalculationService(None).get_market_index_changes(5)
    assert len(calls) == 3  # not retried within the failure window


async def test_index_errors_show_as_unavailable(monkeypatch):
    def broken(symbol, start, end):
        raise ConnectionError("Yahoo is down")

    monkeypatch.setattr(CalculationService, "_index_closes_sync", staticmethod(broken))
    result = await CalculationService(None).get_market_index_changes(3)
    assert result["available"] is True
    assert [idx["available"] for idx in result["indices"]] == [False, False, False]


# ---------------------------------------------------------------- TSP CSV (P0-6, PERF-8)

class FakeTsp:
    """Counts downloads of the DailyTSP CSV."""

    def __init__(self, monkeypatch, *, fail=False):
        self.downloads = 0
        fake = self

        class Client:
            def __init__(self, *args, **kwargs):
                pass

            async def __aenter__(self):
                return self

            async def __aexit__(self, *exc):
                return False

            async def get(self, url):
                fake.downloads += 1
                if fail:
                    raise httpx.ConnectError("DailyTSP is down")
                return httpx.Response(200, text=TSP_CSV, request=httpx.Request("GET", url))

        monkeypatch.setattr(stock_prices.httpx, "AsyncClient", Client)


async def test_tsp_history_reuses_one_download(monkeypatch):
    tsp = FakeTsp(monkeypatch)
    first = await StockPriceService(None).get_tsp_history()
    second = await StockPriceService(None).get_tsp_history()
    assert tsp.downloads == 1
    assert first == second
    assert first["G"][0] == (date(2026, 12, 17), Decimal("19.10"))


async def test_tsp_outage_costs_one_attempt_not_one_per_holding(monkeypatch):
    tsp = FakeTsp(monkeypatch, fail=True)
    service = StockPriceService(None)
    history = await service.get_tsp_history()
    assert history == {}
    # The investments page passes that empty result to every TSP holding.
    results = await asyncio.gather(*(
        service.get_holding_performance(code, "tsp", "7d", tsp_history_cache=history)
        for code in ("G", "C", "L2050")
    ))
    assert results == [None, None, None]
    await StockPriceService(None).get_tsp_history()  # the next page load
    assert tsp.downloads == 1


def refresh_service(last_fetch, latest_stored):
    service = StockPriceService(AsyncMock())
    service._get_setting = AsyncMock(return_value=last_fetch.isoformat() if last_fetch else None)
    service._set_setting = AsyncMock()
    service._latest_tsp_price_date = AsyncMock(return_value=latest_stored)
    service._load_latest_tsp_prices_from_db = AsyncMock(return_value={"G": Decimal("19.00")})
    return service


async def test_recent_tsp_fetch_is_reused_even_though_prices_are_from_yesterday(monkeypatch):
    """The old check also required stored prices dated today, which never happens."""
    tsp = FakeTsp(monkeypatch)
    service = refresh_service(utcnow() - timedelta(hours=2), date.today() - timedelta(days=1))
    prices = await service._refresh_tsp_prices_if_needed()
    assert prices == {"G": Decimal("19.00")}
    assert tsp.downloads == 0


async def test_stale_tsp_fetch_downloads_again(monkeypatch):
    tsp = FakeTsp(monkeypatch)
    service = refresh_service(utcnow() - timedelta(hours=7), date.today() - timedelta(days=1))
    prices = await service._refresh_tsp_prices_if_needed()
    assert prices == {"G": Decimal("19.10"), "C": Decimal("101.50")}
    assert tsp.downloads == 1


async def test_refresh_all_forces_a_fresh_tsp_download(monkeypatch):
    tsp = FakeTsp(monkeypatch)
    await StockPriceService(None).get_tsp_history()  # warms the 1-hour CSV cache
    service = refresh_service(utcnow() - timedelta(minutes=5), date.today())
    await service._refresh_tsp_prices_if_needed(force=True)
    assert tsp.downloads == 2


# ---------------------------------------------------------------- Yahoo history and threads

async def test_yfinance_history_is_cached_per_ticker(monkeypatch):
    calls = []

    def history(ticker):
        calls.append(ticker)
        return [] if ticker == "BAD" else [(date(2026, 12, 17), Decimal("10"))]

    monkeypatch.setattr(StockPriceService, "_fetch_yfinance_history_sync", staticmethod(history))
    for _ in range(3):
        assert await StockPriceService(None)._fetch_yfinance_history("vti") == [(date(2026, 12, 17), Decimal("10"))]
        assert await StockPriceService(None)._fetch_yfinance_history("BAD") == []
    assert calls == ["vti", "BAD"]  # one fetch each; the empty result is remembered too


def test_services_share_one_thread_pool():
    assert StockPriceService(None)._executor is StockPriceService(None)._executor
