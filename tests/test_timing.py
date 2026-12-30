"""Request and outside-call timing logs (ROADMAP ENG-10)."""
import logging

import pytest

from app import timing
from tests.test_page_smoke import client, smoke_app  # noqa: F401 (fixtures)


def test_requests_are_timed_without_the_query_string(client, caplog):  # noqa: F811
    with caplog.at_level(logging.INFO, logger="app.timing"):
        client.get("/transactions/?search=secret-search-term")
        client.get("/static/js/sparkline.js")
    lines = [r.getMessage() for r in caplog.records if r.name == "app.timing"]
    assert any(line.startswith("request GET /transactions/ 200 ") and line.endswith("ms") for line in lines)
    assert not any("secret-search-term" in line for line in lines)
    assert not any("/static/" in line for line in lines)


def test_slow_requests_are_warnings(client, caplog, monkeypatch):  # noqa: F811
    monkeypatch.setattr(timing, "SLOW_REQUEST_MS", -1)
    with caplog.at_level(logging.INFO, logger="app.timing"):
        client.get("/settings/")
    assert any(r.levelno == logging.WARNING and "request GET /settings/" in r.getMessage() for r in caplog.records)


def test_timed_logs_ok_and_error_and_reraises(caplog):
    with caplog.at_level(logging.INFO, logger="app.timing"):
        with timing.timed("tsp.csv"):
            pass
        with pytest.raises(ValueError):
            with timing.timed("yahoo.price", "VTI"):
                raise ValueError("boom")
    lines = [r.getMessage() for r in caplog.records]
    assert lines[0].startswith("external tsp.csv ") and lines[0].endswith(" ok")
    assert lines[1].startswith("external yahoo.price VTI ") and lines[1].endswith(" error")


async def test_price_fetch_is_timed(monkeypatch, caplog):
    from app.services import stock_prices

    class Ticker:
        def __init__(self, symbol):
            self.info = {"currentPrice": 10.5, "shortName": symbol}
    monkeypatch.setattr(stock_prices.yf, "Ticker", Ticker)
    with caplog.at_level(logging.INFO, logger="app.timing"):
        assert stock_prices.StockPriceService._fetch_price_sync("VTI")["price"] == 10.5
    assert any(r.getMessage().startswith("external yahoo.price VTI ") for r in caplog.records)
