"""Scraped external values are validated before they are stored (ROADMAP B-16, B-17, B-13)."""
import json
from datetime import date
from decimal import Decimal
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.database import Base
from app.models import Property, PropertyValueHistory
from app.services.property_valuation import (
    PropertyValuationService,
    parse_scraped_estimate,
)
from app.services.stock_prices import StockPriceService

# ---------------------------------------------------------------- home estimates


@pytest.mark.parametrize("raw, expected", [
    ("552500", Decimal("552500.00")),
    ("$1,234,567", Decimal("1234567.00")),
    (552500, Decimal("552500.00")),
    ("450000.4", Decimal("450000.40")),
])
def test_plausible_estimates_are_accepted(raw, expected):
    assert parse_scraped_estimate(raw) == expected


@pytest.mark.parametrize("raw", [
    None, "", "NaN", "nan", "Infinity", "-Infinity", "sNaN", "0", "-350000",
    "999",            # below any real home value: a mis-parsed number
    "1000000000",     # $1B+: a parse error, and near the column's limit
    "1e15", "abc",
])
def test_implausible_estimates_are_rejected(raw):
    assert parse_scraped_estimate(raw) is None


ZILLOW_CACHE = '<html><body><script>window.x = {{"gdpClientCache": {{"zestimate":{}}}}};</script></body></html>'
REDFIN_LD = ('<html><head><script type="application/ld+json">'
             '{{"@type": "Product", "offers": {{"price": "{}"}}}}</script></head></html>')


@pytest.mark.parametrize("html, ok", [
    (ZILLOW_CACHE.format(612300), True),
    (ZILLOW_CACHE.format(0), False),
])
async def test_zillow_zero_is_not_an_estimate(html, ok):
    service = PropertyValuationService(None)
    service._fetch_with_headers = AsyncMock(return_value=html)
    result = await service.fetch_zillow_estimate("https://www.zillow.com/homedetails/x/123_zpid/")
    if ok:
        assert result == {"estimate": Decimal("612300.00"), "zpid": "123", "source": "zillow"}
    else:
        assert result is None


@pytest.mark.parametrize("price, ok", [("475000", True), ("NaN", False), ("Infinity", False), ("0", False)])
async def test_redfin_non_finite_price_is_not_an_estimate(price, ok):
    service = PropertyValuationService(None)
    service._fetch_with_headers = AsyncMock(return_value=REDFIN_LD.format(price))
    result = await service.fetch_redfin_estimate("https://www.redfin.com/x")
    assert (result is not None) is ok
    if ok:
        assert result["estimate"] == Decimal("475000.00")


@pytest.fixture
async def db(tmp_path):
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path}/value.db")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    async with async_sessionmaker(engine, expire_on_commit=False)() as session:
        yield session
    await engine.dispose()


@pytest.mark.parametrize("scraped", [ZILLOW_CACHE.format(0), REDFIN_LD.format("NaN")])
async def test_rejected_estimate_leaves_stored_value_untouched(db, scraped):
    prop = Property(name="Home", address="1 Main", city="Town", state="NY", zip_code="10000",
                    current_value=Decimal("500000.00"), zillow_url="https://www.zillow.com/homedetails/x/1_zpid/")
    db.add(prop)
    await db.commit()
    service = PropertyValuationService(db)
    service._fetch_with_headers = AsyncMock(return_value=scraped)

    await service.update_property_value(str(prop.id))

    await db.refresh(prop)
    assert prop.current_value == Decimal("500000.00")
    assert (await db.scalars(select(PropertyValueHistory))).all() == []


# ---------------------------------------------------------------- TSP prices

TSP_HEADER = "Date,G Fund,F Fund,C Fund,L 2050\n"


@pytest.mark.parametrize("bad", ["NaN", "Infinity", "-Infinity", "0", "-12.5", "abc", "100000"])
def test_tsp_latest_row_skips_unusable_prices(bad):
    csv_text = TSP_HEADER + f"12/04/2026,18.9012,{bad},101.2345,\n"
    price_date, prices = StockPriceService(None)._parse_tsp_latest_row(csv_text)
    assert price_date == date(2026, 12, 4)
    assert prices == {"G": Decimal("18.9012"), "C": Decimal("101.2345")}
    assert all(p.is_finite() and p > 0 for p in prices.values())


def test_tsp_row_with_no_usable_prices_is_ignored():
    csv_text = TSP_HEADER + "12/05/2026,NaN,NaN,NaN,NaN\n" + "12/04/2026,18.90,20.10,101.00,30.00\n"
    price_date, _ = StockPriceService(None)._parse_tsp_latest_row(csv_text)
    assert price_date == date(2026, 12, 4)


@pytest.mark.parametrize("rows", [
    ["12/04/2026,18.90,20.10,101.00,30.00", "12/03/2026,18.80,20.00,100.00,29.00"],  # newest first
    ["12/03/2026,18.80,20.00,100.00,29.00", "12/04/2026,18.90,20.10,101.00,30.00"],  # oldest first
])
def test_tsp_latest_row_is_the_newest_date_in_any_order(rows):
    price_date, prices = StockPriceService(None)._parse_tsp_latest_row(TSP_HEADER + "\n".join(rows) + "\n")
    assert price_date == date(2026, 12, 4)
    assert prices["G"] == Decimal("18.90")


async def test_tsp_history_skips_non_finite_prices():
    csv_text = TSP_HEADER + "12/04/2026,18.90,NaN,101.00,Infinity\n12/03/2026,18.80,20.00,100.00,29.00\n"
    service = StockPriceService(None)

    class Response:
        text = csv_text

        def raise_for_status(self):
            pass

    class Client:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

        async def get(self, url):
            return Response()

    import app.services.stock_prices as module
    original = module.httpx.AsyncClient
    module.httpx.AsyncClient = lambda *a, **k: Client()
    try:
        history = await service.get_tsp_history()
    finally:
        module.httpx.AsyncClient = original
    assert history["F"] == [(date(2026, 12, 3), Decimal("20.00"))]
    assert history["L2050"] == [(date(2026, 12, 3), Decimal("29.00"))]
    assert all(p.is_finite() for series in history.values() for _, p in series)


# ---------------------------------------------------------------- fallback across methods

def page(*parts):
    return "<html><head>" + "".join(parts) + "</head><body></body></html>"


def cache(*zestimates):
    entries = ",".join(f'"h{i}": {{"zestimate":{z}}}' for i, z in enumerate(zestimates))
    return f'<script>window.x = {{"gdpClientCache": {{{entries}}}}};</script>'


def ld(*prices, product=True):
    offers = [{"price": p} for p in prices]
    kind = '"@type": "Product", ' if product else ""
    return f'<script type="application/ld+json">{{{kind}"offers": {json.dumps(offers if len(offers) > 1 else offers[0])}}}</script>'


def meta(price):
    return f'<meta property="product:price:amount" content="{price}">'


@pytest.mark.parametrize("html, expected", [
    # A bad first value no longer ends the search (the scraper gap)...
    (page(cache(0, 612300)), "612300"),                   # later entry in the same cache
    (page(cache(0), meta("598000")), "598000"),           # a later method
    (page(cache(0), ld("NaN", "605000", product=False)), "605000"),  # JSON-LD offers list
    (page(cache(0), "<p>Zestimate®: $587,400</p>"), "587400"),  # last-resort page text
    # ...and a good first value still wins, as before.
    (page(cache(612300), meta("1")), "612300"),
    (page(cache(612300, 999999)), "612300"),
    (page(cache(0), meta("0")), None),
])
async def test_zillow_tries_later_candidates_after_a_bad_one(html, expected):
    service = PropertyValuationService(None)
    service._fetch_with_headers = AsyncMock(return_value=html)
    result = await service.fetch_zillow_estimate("https://www.zillow.com/homedetails/x/123_zpid/")
    if expected is None:
        assert result is None
    else:
        assert result == {"estimate": Decimal(expected + ".00"), "zpid": "123", "source": "zillow"}


@pytest.mark.parametrize("html, expected", [
    (page('<div class="statsValue">$0</div>', ld("475000")), "475000"),
    (page('<div class="statsValue">$0</div>', ld("NaN"), meta("462000")), "462000"),
    (page('<div class="statsValue">$481,000</div>', ld("475000")), "481000"),
    (page(ld("475000", product=False)), None),  # Redfin only trusts Product offers
])
async def test_redfin_tries_later_candidates_after_a_bad_one(html, expected):
    service = PropertyValuationService(None)
    service._fetch_with_headers = AsyncMock(return_value=html)
    result = await service.fetch_redfin_estimate("https://www.redfin.com/x")
    if expected is None:
        assert result is None
    else:
        assert result == {"estimate": Decimal(expected + ".00"), "source": "redfin"}
