"""The price and listing parsers against saved responses (ROADMAP ENG-11).

Fixtures are in tests/fixtures/external (see its README). And the stale-price
badge, from Holding.last_price_updated.
"""
import json
from datetime import date, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import pandas as pd
import pytest

from app.price_age import STALE_PRICE_HOURS, price_is_stale
from app.services import stock_prices
from app.services.calculations import CalculationService
from app.services.property_valuation import PropertyValuationService
from app.services.stock_prices import StockPriceService
from app.timeutils import utcnow

FIXTURES = Path(__file__).parent / "fixtures" / "external"


def fixture(name):
    return (FIXTURES / name).read_text()


# ---- TSP

def test_tsp_latest_row():
    service = StockPriceService(db=None)
    price_date, prices = service._parse_tsp_latest_row(fixture("tsp_close.csv"))
    assert price_date == date(2026, 12, 24)
    assert prices["G"] == Decimal("19.0123") and prices["C"] == Decimal("98.7654")
    assert prices["LINCOME"] == Decimal("26.1234") and prices["L2065"] == Decimal("18.8543")
    assert set(prices) == set(StockPriceService.TSP_CODE_TO_NAME)


def test_tsp_history_skips_blank_cells():
    history = StockPriceService(db=None)._parse_tsp_history(fixture("tsp_close.csv"))
    assert len(history["C"]) == 3
    assert len(history["F"]) == 2  # 12/22 has no F price
    assert (date(2026, 12, 23), Decimal("87.0123")) in history["S"]


# ---- Yahoo

def _fake_ticker(monkeypatch, info=None, history=None):
    class Ticker:
        def __init__(self, symbol):
            self.info = info

        def history(self, **kwargs):
            return history
    monkeypatch.setattr(stock_prices.yf, "Ticker", Ticker)
    import yfinance
    monkeypatch.setattr(yfinance, "Ticker", Ticker)


def test_yahoo_quote(monkeypatch):
    _fake_ticker(monkeypatch, info=json.loads(fixture("yahoo_info.json")))
    quote = StockPriceService._fetch_price_sync("vti")
    assert quote == {"ticker": "VTI", "name": "Vanguard Total Stock Market ETF", "price": 312.47,
                     "previous_close": 310.92, "currency": "USD"}


def test_yahoo_quote_without_a_price(monkeypatch):
    _fake_ticker(monkeypatch, info=json.loads(fixture("yahoo_info_delisted.json")))  # json reads NaN
    assert StockPriceService._fetch_price_sync("OLDCO")["price"] is None


def test_yahoo_history_skips_missing_closes(monkeypatch):
    frame = pd.read_csv(FIXTURES / "yahoo_history.csv", index_col="Date")
    frame.index = pd.to_datetime(frame.index, utc=True).tz_convert("America/New_York")
    _fake_ticker(monkeypatch, history=frame)
    closes = CalculationService._index_closes_sync("^GSPC", date(2026, 12, 21), date(2026, 12, 25))
    assert [d for d, _ in closes] == [date(2026, 12, 21), date(2026, 12, 22), date(2026, 12, 24)]
    assert closes[-1][1] == Decimal("5970.84")


# ---- Zillow / Redfin

@pytest.mark.parametrize("name,url,estimate,zpid", [
    ("zillow_apollo.html", "https://www.zillow.com/homedetails/123-Example-St/11111111_zpid/", "452300.00", "11111111"),
    ("zillow_next_data.html", "https://www.zillow.com/homedetails/456-Sample-Ave/22222222_zpid/", "318900.00", "22222222"),
])
async def test_zillow_estimate(monkeypatch, name, url, estimate, zpid):
    service = PropertyValuationService(db=None)

    async def fetch(_url):
        return fixture(name)
    monkeypatch.setattr(service, "_fetch_with_headers", fetch)
    result = await service.fetch_zillow_estimate(url)
    # The Apollo fixture lists a zestimate of 0 first: the search goes past it.
    assert result == {"estimate": Decimal(estimate), "zpid": zpid, "source": "zillow"}


async def test_redfin_estimate(monkeypatch):
    service = PropertyValuationService(db=None)

    async def fetch(_url):
        return fixture("redfin_listing.html")
    monkeypatch.setattr(service, "_fetch_with_headers", fetch)
    result = await service.fetch_redfin_estimate("https://www.redfin.com/XX/Town/789-Test-Rd/home/1")
    assert result == {"estimate": Decimal("615500.00"), "source": "redfin"}  # the estimate, not the list price


async def test_a_page_without_an_estimate_is_none(monkeypatch):
    service = PropertyValuationService(db=None)

    async def fetch(_url):
        return "<html><body><h1>Please verify you're a human</h1></body></html>"
    monkeypatch.setattr(service, "_fetch_with_headers", fetch)
    assert await service.fetch_zillow_estimate("https://www.zillow.com/homedetails/x/1_zpid/") is None


# ---- Stale prices

def test_price_is_stale():
    now = datetime(2026, 12, 28, 12, 0)
    assert not price_is_stale(None, now)
    assert not price_is_stale(now - timedelta(hours=STALE_PRICE_HOURS), now)
    assert price_is_stale(now - timedelta(hours=STALE_PRICE_HOURS, minutes=1), now)


def test_stale_badge_in_templates():
    from types import SimpleNamespace

    from app.template_utils import Jinja2Templates

    env = Jinja2Templates(directory="app/templates").env
    template = env.from_string("{% if h.last_price_updated is stale_price %}stale{% endif %}")
    assert template.render(h=SimpleNamespace(last_price_updated=utcnow() - timedelta(days=3))) == "stale"
    assert template.render(h=SimpleNamespace(last_price_updated=utcnow())) == ""
    for path in ("app/templates/holdings/index.html", "app/templates/investments/partials/all_holdings.html"):
        assert "is stale_price" in Path(path).read_text()


async def test_zillow_apollo_unescaped_still_reads(monkeypatch):
    """The form the parser read before the fixtures: plain (unescaped) JSON."""
    service = PropertyValuationService(db=None)
    html = fixture("zillow_apollo.html").replace('\\\\\\"', '"').replace('\\"', '"')

    async def fetch(_url):
        return html
    monkeypatch.setattr(service, "_fetch_with_headers", fetch)
    assert '"zestimate":452300' in html
    result = await service.fetch_zillow_estimate("https://www.zillow.com/homedetails/x/11111111_zpid/")
    assert result["estimate"] == Decimal("452300.00")
