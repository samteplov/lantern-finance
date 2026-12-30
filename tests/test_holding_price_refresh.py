"""The per-holding refresh button shows its result (ROADMAP UI-19).

It uses hx-swap="none", so the route's <script>reload()</script> and
<script>alert()</script> partials were never run: the price was saved but the
page didn't change, and failures were invisible. And because the service
returns the holding even when the fetch fails, a holding with an old price was
reported as a success.
"""
import uuid
from decimal import Decimal
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.services.stock_prices import StockPriceService
from tests.seed_data import IDS
from tests.test_page_smoke import client, smoke_app  # noqa: F401

ORIGIN = {"Origin": "https://testserver"}
URL = f"/holdings/{IDS['holding_stock']}/refresh-price"


def price_of(client):  # noqa: F811
    page = client.get(f"/holdings/account/{IDS['brokerage']}")
    assert page.status_code == 200
    return page.text


@pytest.fixture
def quote(monkeypatch):
    state = {"price": None}

    async def fake(self, ticker, price_source="yfinance"):
        return {"price": state["price"], "name": "Total Market"} if state["price"] else None

    monkeypatch.setattr(StockPriceService, "fetch_price_for_source", fake)
    return state


def test_success_reloads_the_page(client, quote):  # noqa: F811
    quote["price"] = 432.10
    response = client.post(URL, headers=ORIGIN)
    assert response.status_code == 200
    assert response.headers["HX-Refresh"] == "true"
    assert "<script" not in response.text
    assert "432.10" in price_of(client)


def test_failed_fetch_is_an_error_the_toast_shows(client, quote):  # noqa: F811
    """The seeded holding already has a price, which used to read as success."""
    quote["price"] = None
    response = client.post(URL, headers=ORIGIN)
    assert response.status_code == 502
    assert "HX-Refresh" not in response.headers
    assert response.text == "Could not fetch a price for VTI. The previous price was kept."


def test_unknown_and_malformed_holdings(client, quote):  # noqa: F811
    assert client.post(f"/holdings/{uuid.uuid4()}/refresh-price", headers=ORIGIN).status_code == 404
    assert client.post("/holdings/not-a-uuid/refresh-price", headers=ORIGIN).status_code == 404


def test_ticker_in_the_error_is_escaped(client, quote, monkeypatch):  # noqa: F811
    """base.html's toast parses the body as HTML, so the ticker must be escaped."""
    from app.models import Holding

    real_get = None

    async def tampered_get(self, model, ident, **kwargs):
        obj = await real_get(self, model, ident, **kwargs)
        if isinstance(obj, Holding):
            self.expunge(obj)  # detached, so the change is never written to the shared seed
            obj.ticker = "<img src=x onerror=alert(1)>"
        return obj

    from sqlalchemy.ext.asyncio import AsyncSession

    real_get = AsyncSession.get
    monkeypatch.setattr(AsyncSession, "get", tampered_get)
    response = client.post(URL, headers=ORIGIN)
    assert response.status_code == 502
    assert "<img" not in response.text
    assert "&lt;img" in response.text


def test_button_is_labelled_and_guarded():
    text = Path("app/templates/holdings/index.html").read_text()
    start = text.index('hx-post="/holdings/{{ holding.id }}/refresh-price"')
    button = text[text.rindex("<button", 0, start):text.index(">", start)]
    assert 'hx-disabled-elt="this"' in button
    assert 'aria-label="Refresh price for {{ holding.ticker }}"' in button


def test_script_partials_are_gone():
    for name in ("price_updated.html", "price_error.html"):
        assert not Path("app/templates/holdings/partials", name).exists()
