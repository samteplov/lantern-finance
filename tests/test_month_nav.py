"""Shared month navigation (ROADMAP UI-40): one Prev / picker / Next control on
the Dashboard summary, Reports, Budgets and the rental pages."""
import re
from datetime import date

import pytest

from app.periods import month_nav, shift_month
from tests.seed_data import IDS
from tests.test_page_smoke import TODAY, client, smoke_app  # noqa: F401 (fixtures)
from tests.test_ui_bugs_v02 import _dialect, with_db

FIXED = date(2026, 12, 27)


@pytest.mark.parametrize("ym, delta, expected", [
    ((2026, 1), -1, (2025, 12)), ((2026, 12), 1, (2027, 1)), ((2026, 3), -15, (2024, 12)), ((2026, 5), 0, (2026, 5)),
])
def test_shift_month(ym, delta, expected):
    assert shift_month(*ym, delta) == expected


def test_month_nav_links_and_limits():
    nav = month_nav(2026, 11, "/reports/", today=FIXED)
    assert nav["value"] == "2026-11" and nav["label"] == "November 2026"
    assert nav["prev_url"] == "/reports/?period=2026-10"
    assert nav["next_url"] == "/reports/?period=2026-12"
    assert not nav["is_current"] and nav["current_url"] == "/reports/?period=2026-12"
    current = month_nav(2026, 12, "/reports/", today=FIXED)
    assert current["next_url"] is None and current["is_current"] and current["max"] == "2026-12"
    ahead = month_nav(2026, 12, "/budgets/", today=FIXED, allow_future=True)
    assert ahead["next_url"] == "/budgets/?period=2027-01" and ahead["max"] == "9998-12"
    assert month_nav(1900, 1, "/x", today=FIXED)["prev_url"] is None


def test_month_nav_keeps_other_parameters():
    nav = month_nav(2026, 11, "/properties/abc", today=FIXED, keep={"search": "a b&c", "empty": ""})
    assert nav["prev_url"] == "/properties/abc?search=a+b%26c&period=2026-10"
    assert nav["keep"] == {"search": "a b&c"}


def last_month():
    return (TODAY.replace(day=1) - date.resolution).replace(day=1)


@pytest.mark.parametrize("path", ["/reports/", "/budgets/", "/properties/"])
def test_pages_show_the_navigator(client, path):  # noqa: F811
    lm = last_month()
    html = client.get(path, params={"period": f"{lm:%Y-%m}"}).text
    assert f'<input type="month" name="period" value="{lm:%Y-%m}"' in html
    assert 'aria-label="Previous month"' in html and "This month" in html


def test_reports_offers_no_month_after_this_one(client):  # noqa: F811
    html = client.get("/reports/").text
    assert 'aria-label="Next month"' not in html and "This month</a>" not in html


def test_budgets_can_go_ahead(client):  # noqa: F811
    assert 'aria-label="Next month"' in client.get("/budgets/").text


def test_rental_detail_takes_period_and_still_takes_year_month(client):  # noqa: F811
    lm = last_month()
    by_period = client.get(f"/properties/{IDS['property']}", params={"period": f"{lm:%Y-%m}", "search": "rent"}).text
    by_parts = client.get(f"/properties/{IDS['property']}", params={"year": lm.year, "month": lm.month}).text
    for html in (by_period, by_parts):
        assert f'value="{lm:%Y-%m}"' in html
        assert f"Month · {lm:%Y-%m}" in html
    assert '<input type="hidden" name="search" value="rent">' in by_period  # the search survives a month change


def test_dashboard_summary_follows_the_period(client):  # noqa: F811
    if with_db(client, _dialect) != "postgresql":
        pytest.skip("the dashboard uses date_trunc (POSTGRES_ONLY in the smoke test)")
    lm = last_month()
    html = client.get("/", params={"period": f"{lm:%Y-%m}"}).text
    assert f"{lm:%B %Y} Summary" in html
    assert f"year={lm.year}&month={lm.month}&metric=income" in html.replace("&amp;", "&")
    assert f'href="/budgets?period={lm:%Y-%m}"' in html
    # Window selectors keep the month.
    assert f'<input type="hidden" name="period" value="{lm:%Y-%m}" />' in html
    future = client.get("/", params={"period": "2999-01"}).text
    assert f"{TODAY:%B %Y} Summary" in future  # no future summary


def test_properties_list_still_takes_year_and_month(client):  # noqa: F811
    lm = last_month()
    html = client.get("/properties/", params={"year": lm.year, "month": lm.month}).text
    assert f'<input type="month" name="period" value="{lm:%Y-%m}"' in html


def test_keep_inputs_sit_outside_the_join(client):  # noqa: F811
    html = client.get(f"/properties/{IDS['property']}", params={"search": "rent"}).text
    nav = re.search(r'<form method="get" action="/properties/[^"]+" role="group".*?</form>', html, re.S).group(0)
    join = re.search(r'<div class="join">(.*?)</div>', nav, re.S).group(1)
    assert 'type="hidden"' not in join and 'type="hidden"' in nav


def test_month_input_only_submits_whole_months(client):  # noqa: F811
    html = client.get("/reports/").text
    assert "/^\\d{4}-(0[1-9]|1[0-2])$/.test(this.value)" in html


def test_dashboard_forecast_account_returns_to_the_same_view(client):  # noqa: F811
    lm = last_month()
    response = client.post("/dashboard/forecast-account", follow_redirects=False,
                           headers={"Origin": "https://testserver"},
                           data={"account_id": "", "period": f"{lm:%Y-%m}", "net_worth_window": "1y", "evil": "x"})
    assert response.status_code == 303
    assert response.headers["location"] == f"/?period={lm:%Y-%m}&net_worth_window=1y"
