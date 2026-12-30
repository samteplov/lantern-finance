"""The shared money filter (ROADMAP UI-12): sign before the dollar sign."""
from decimal import Decimal

import re

import pytest

from app.formatting import DASH, money
from tests.test_page_smoke import client, smoke_app  # noqa: F401 (fixtures)


@pytest.mark.parametrize("value, kwargs, expected", [
    (Decimal("1234.5"), {}, "$1,234.50"),
    (Decimal("-1234.5"), {}, "-$1,234.50"),
    (-1234.5, {"places": 0}, "-$1,234"),
    (Decimal("0"), {}, "$0.00"),
    (Decimal("-0.004"), {}, "$0.00"),  # rounds to zero: no "-$0.00"
    (Decimal("-0.4"), {"places": 0}, "$0"),
    (Decimal("12.5"), {"sign": True}, "+$12.50"),
    (Decimal("-12.5"), {"sign": True}, "-$12.50"),
    (Decimal("0"), {"sign": True}, "$0.00"),
    (Decimal("0.001"), {"sign": True}, "$0.00"),
    (7, {}, "$7.00"),
    ("15.25", {}, "$15.25"),
])
def test_money(value, kwargs, expected):
    assert money(value, **kwargs) == expected


@pytest.mark.parametrize("value", [None, "abc", Decimal("NaN"), float("inf"), True])
def test_money_shows_a_dash_for_non_numbers(value):
    assert money(value) == DASH


def test_templates_no_longer_format_money_by_hand():
    import pathlib
    import re
    offenders = [f"{p}:{i}" for p in pathlib.Path("app/templates").rglob("*.html")
                 for i, line in enumerate(p.read_text().splitlines(), 1)
                 # money formats in either quote style: ${{ "{:,.2f}"..., '${:,.2f}'..., '{:+,.2f}'...
                 if re.search(r"""\$\{\{ *['"]\{:[+,]*\.\d+f\}['"]\.format|['"]\$\{:[+,]*\.\d+f\}['"]\.format"""
                              r"""|['"]\{:\+,\.\d+f\}['"]\.format""", line)]
    assert offenders == []  # use {{ amount|money }} (-$1,234.56, not $-1,234.56)


def test_single_quoted_money_now_uses_the_filter(client):  # noqa: F811
    html = client.get("/properties/").text
    assert re.search(r"Net: -?\$[\d,]+\.\d\d", html)
    assert "$-" not in html
