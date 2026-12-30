from datetime import date
from decimal import Decimal

import pytest

from app.money import finite_positive, parse_decimal, parse_money
from app.services.forecast import _nth_occurrence


@pytest.mark.parametrize("raw", ["nan", "NaN", "Infinity", "-inf", "abc", "", None, "1e10"])
def test_parse_money_rejects_non_finite_and_oversized(raw):
    with pytest.raises(ValueError):
        parse_money(raw)


def test_parse_money_normalizes():
    assert parse_money("$1,234.567") == Decimal("1234.57")
    assert parse_money("-45") == Decimal("-45.00")


def test_parse_decimal_keeps_precision_and_rejects_negative():
    assert parse_decimal("12.345678", "Shares") == Decimal("12.345678")
    with pytest.raises(ValueError):
        parse_decimal("-1", "Shares")
    with pytest.raises(ValueError):
        parse_decimal("nan", "Shares")


def test_finite_positive_filters_nan_and_nonpositive():
    assert finite_positive(float("nan")) is None
    assert finite_positive(0) is None
    assert finite_positive(None) is None
    assert finite_positive(101.5) == Decimal("101.5")


def test_monthly_occurrence_keeps_anchor_day_after_short_month():
    anchor = date(2026, 1, 31)
    assert [_nth_occurrence(anchor, "monthly", n) for n in range(4)] == [
        date(2026, 1, 31), date(2026, 2, 28), date(2026, 3, 31), date(2026, 4, 30),
    ]


def test_annual_leap_day_returns_after_non_leap_years():
    anchor = date(2024, 2, 29)
    assert _nth_occurrence(anchor, "annually", 1) == date(2025, 2, 28)
    assert _nth_occurrence(anchor, "annually", 4) == date(2028, 2, 29)


def test_weekly_and_biweekly_occurrences():
    anchor = date(2026, 11, 13)
    assert _nth_occurrence(anchor, "weekly", 2) == date(2026, 11, 27)
    assert _nth_occurrence(anchor, "biweekly", 1) == date(2026, 11, 27)
