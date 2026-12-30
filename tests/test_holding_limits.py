"""Holding inputs that don't fit their columns get a 400, not a 500.

Regression for ROADMAP B-19: on Postgres, ``cost_basis / shares`` with a tiny share
count overflowed ``cost_basis_per_share`` (Numeric(14, 4)), and a ticker longer
than 20 characters overflowed ``String(20)``; both returned 500. SQLite doesn't
enforce either limit, so the Postgres pass (TEST_DATABASE_URL) is the real check.
"""
import pytest
from fastapi.testclient import TestClient

from tests.seed_data import IDS
from tests.test_page_smoke import client, smoke_app  # noqa: F401  (fixtures)

ORIGIN = {"Origin": "https://testserver"}


def probe(client):  # noqa: F811
    # A crash comes back as a 500 response instead of raising in the test.
    return TestClient(client.app, base_url="https://testserver", cookies=client.cookies,
                      raise_server_exceptions=False)


def holding_form(**overrides):
    form = {"ticker": "B19TEST", "price_source": "yfinance", "holding_class": "uncategorized",
            "shares": "10", "cost_basis": "1000"}
    form.update(overrides)
    return form


@pytest.mark.parametrize("overrides, message", [
    ({"shares": "0.000001", "cost_basis": "50000"}, "Cost basis per share is too large"),
    ({"ticker": "X" * 21}, "20 characters or fewer"),
    ({"ticker": "   "}, "Ticker is required"),
    ({"price_source": "y" * 30}, "Unknown price source"),
], ids=["per-share-overflow", "long-ticker", "blank-ticker", "unknown-source"])
def test_create_rejects_values_that_dont_fit(client, overrides, message):  # noqa: F811
    response = probe(client).post(f"/holdings/account/{IDS['brokerage']}",
                                  data=holding_form(**overrides), headers=ORIGIN)
    assert response.status_code == 400, response.text[:500]
    assert message in response.text


@pytest.mark.parametrize("overrides, message", [
    ({"shares": "0.000001", "cost_basis": "50000"}, "Cost basis per share is too large"),
    ({"ticker": "X" * 21}, "20 characters or fewer"),
    ({"price_source": "y" * 30}, "Unknown price source"),
], ids=["per-share-overflow", "long-ticker", "unknown-source"])
def test_update_rejects_values_that_dont_fit(client, overrides, message):  # noqa: F811
    response = probe(client).put(f"/holdings/{IDS['holding_stock']}",
                                 data=holding_form(**overrides), headers=ORIGIN)
    assert response.status_code == 400, response.text[:500]
    assert message in response.text


def test_ordinary_holding_still_saves(client):  # noqa: F811
    response = probe(client).post(f"/holdings/account/{IDS['brokerage']}",
                                  data=holding_form(ticker="b19ok", shares="0.5", cost_basis="250"),
                                  headers=ORIGIN)
    assert response.status_code == 200, response.text[:500]
    assert response.headers.get("HX-Redirect") == f"/holdings/account/{IDS['brokerage']}"
    page = client.get(f"/holdings/account/{IDS['brokerage']}")
    assert "B19OK" in page.text
