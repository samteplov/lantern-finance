"""``period=YYYY-MM`` never reaches date() out of range.

Regression for ROADMAP B-18: /budgets?period=0-1, /budgets?period=9999-12 and
/reports?period=10000-1 returned 500, and /reports also accepted month 13.
"""
from datetime import date

import pytest

from app.periods import parse_period
from tests.test_page_smoke import client, smoke_app  # noqa: F401  (fixtures)

TODAY = date(2026, 12, 19)


@pytest.mark.parametrize("period, expected", [
    ("2026-03", (2026, 3)),
    ("1900-01", (1900, 1)),
    ("9998-12", (9998, 12)),
    (" 2025-7", (2025, 7)),
])
def test_valid_periods(period, expected):
    assert parse_period(period, TODAY) == expected


@pytest.mark.parametrize("period", [
    None, "", "2026", "abc-1", "2026-x", "0-1", "1899-12", "9999-12", "10000-1",
    "2026-0", "2026-13", "-1-5", "2026-03-01",
])
def test_bad_periods_fall_back_to_this_month(period):
    assert parse_period(period, TODAY) == (2026, 12)


@pytest.mark.parametrize("url", [
    "/budgets/?period=0-1", "/budgets/?period=9999-12", "/budgets/?period=2026-13",
    "/reports/?period=10000-1", "/reports/?period=0-5", "/reports/?period=2026-13",
])
def test_pages_render_with_out_of_range_period(client, url):  # noqa: F811
    response = client.get(url)
    assert response.status_code == 200, response.text[:500]


def test_reports_period_still_selects_the_month(client):  # noqa: F811
    response = client.get("/reports/?period=2025-03")
    assert response.status_code == 200
    assert "/reports/drilldown?year=2025&amp;month=3&amp;" in response.text or \
        "/reports/drilldown?year=2025&month=3&" in response.text
