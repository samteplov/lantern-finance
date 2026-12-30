import asyncio
from datetime import date
from decimal import Decimal
from unittest.mock import AsyncMock

import pytest
from jinja2 import Environment, FileSystemLoader

from app.formatting import money

from app.services.stock_prices import StockPriceService


@pytest.mark.parametrize("invalid", ["NaN", "sNaN", "Infinity", "-Infinity", "0"])
@pytest.mark.parametrize("endpoint", [0, 1])
@pytest.mark.parametrize("source", ["yfinance", "tsp"])
def test_invalid_performance_endpoints_render_as_unavailable(invalid, endpoint, source):
    points = [(date(2026, 10, 1), Decimal("100")),
              (date(2026, 10, 8), Decimal("110"))]
    points[endpoint] = (points[endpoint][0], Decimal(invalid))
    service = StockPriceService(None)
    service._fetch_yfinance_history = AsyncMock(return_value=points)

    performance = asyncio.run(service.get_holding_performance(
        "G", source, "7d", tsp_history_cache={"G": points},
    ))

    assert performance is None
    env = Environment(loader=FileSystemLoader("app/templates"))
    env.filters["money"] = money  # registered by app.template_utils in the app
    template = env.get_template(
        "investments/partials/top_holdings_performance.html"
    )
    html = template.render(performance_window="7d", performance_rows=[{
        "ticker": "G", "name": "Test holding", "price_source": source,
        "market_value": Decimal("1000"), "performance": performance,
    }])
    assert "Test holding" in html
    assert html.count("—") == 3
    assert "text-success" not in html
    assert "text-error" not in html


@pytest.mark.parametrize("end_price,change", [("110", "10"), ("90", "-10"), ("100", "0")])
def test_finite_performance_preserves_window_and_changes(end_price, change):
    result = StockPriceService._compute_change_from_series([
        (date(2026, 10, 9), Decimal(end_price)),
        (date(2026, 10, 1), Decimal("100")),
        (date(2026, 10, 3), Decimal("105")),
    ], 7)

    assert result == {
        "start_date": date(2026, 10, 1), "end_date": date(2026, 10, 9),
        "start_price": Decimal("100"), "end_price": Decimal(end_price),
        "change": Decimal(change), "change_pct": Decimal(change),
    }


def test_invalid_fallback_baseline_is_unavailable():
    assert StockPriceService._compute_change_from_series([
        (date(2026, 10, 7), Decimal("NaN")),
        (date(2026, 10, 8), Decimal("110")),
    ], 7) is None


def test_empty_history_is_unavailable():
    assert StockPriceService._compute_change_from_series([], 7) is None
