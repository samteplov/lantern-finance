"""UI bug batch 3 (ROADMAP UI-7, UI-9, UI-10, UI-21, UI-23, UI-24, UI-37).

Uses the smoke test's logged-in client on the shared seed (SQLite, plus
Postgres when TEST_DATABASE_URL is set).
"""
import asyncio
import re

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker

from tests.seed_data import IDS
from tests.test_page_smoke import client, smoke_app  # noqa: F401 (fixtures)

ORIGIN = {"Origin": "https://testserver"}
HTMX = {"HX-Request": "true", **ORIGIN}


def summary_delta_class(html, label):
    """CSS class of the Δ cell (second to last, before Total) in the summary row named label."""
    row = re.search(r"<tr[^>]*>(?:(?!</tr>).)*?>\s*" + re.escape(label) + r"\s*<(?:(?!</tr>).)*</tr>", html, re.S)
    assert row, label
    cells = re.findall(r'<td class="text-right ([^"]*)">', row.group(0))
    return cells[-2]


def test_ui7_spending_increase_is_red_and_net_increase_is_green(client):  # noqa: F811
    if client.backend != "postgres":
        pytest.skip("Monthly Comparison uses date_trunc (Postgres only)")
    html = client.get("/reports/monthly-comparison").text
    # The seed's spending and Net both rise in the current month.
    assert "text-error" in summary_delta_class(html, "Spending")
    assert "text-success" in summary_delta_class(html, "Net")


def test_ui7_delta_colours_for_every_row_type(client, monkeypatch):  # noqa: F811
    """Stub the comparison so every row type, zero and rounding-to-zero cases render on SQLite too."""
    from decimal import Decimal as D

    from app.services.calculations import CalculationService

    months = [{"year": 2026, "month": 11, "label": "Nov"}, {"year": 2026, "month": 12, "label": "Dec"}]

    def row(key, delta, **extra):
        return {"key": key, "label": f"L-{key}", "values": [D("0"), D("0")], "avg": D("0"),
                "total": D("0"), "delta": D(delta), "drilldown_section": None, "drilldown_bucket": None, **extra}

    summary_keys = ["income", "rental_income", "spending", "rental_expense", "contributions",
                    "employer_contributions", "net"]
    sections = ["income", "rental_income", "spending", "rental_expense", "contributions"]

    def matrix(delta):
        return {"months": months,
                "summary_rows": [row(k, delta) for k in summary_keys],
                "sections": [{"key": k, "label": f"S-{k}",
                              "rows": [row(k, delta, category_id=f"cat-{k}", category_name=f"C-{k}", bucket=None)]}
                             for k in sections]}

    def delta_classes(html):
        return re.findall(r'<td class="text-right (text-[a-z-]+(?:/70)?)">\s*[+-]?\$', html)

    for delta, rise_bad, rise_good in [("50", "text-error", "text-success"),
                                       ("-50", "text-success", "text-error"),
                                       ("0", "text-base-content/70", "text-base-content/70"),
                                       ("0.4", "text-base-content/70", "text-base-content/70"),
                                       ("-0.4", "text-base-content/70", "text-base-content/70")]:
        async def fake(self, months=12, _m=matrix(delta), **kwargs):
            return _m
        monkeypatch.setattr(CalculationService, "get_monthly_comparison", fake)
        html = client.get("/reports/monthly-comparison").text
        classes = delta_classes(html)
        keys = summary_keys + sections
        assert len(classes) == len(keys), (delta, classes)
        for key, cls in zip(keys, classes):
            expected = rise_bad if key in ("spending", "rental_expense") else rise_good
            assert cls == expected, (delta, key, cls)
        assert "$-0" not in html and "+$-" not in html


def test_ui9_property_value_accepts_any_amount(client):  # noqa: F811
    html = client.get(f"/properties/{IDS['property']}").text
    assert 'step="1000"' not in html
    assert 'step="0.01"' in html


def test_ui10_holdings_pages_highlight_investments(client):  # noqa: F811
    html = client.get(f"/holdings/account/{IDS['brokerage']}").text
    assert re.search(r'<a href="/investments" class="active">', html)


def test_ui21_filtering_updates_the_header_count(client):  # noqa: F811
    full = client.get("/transactions/").text
    assert full.count('id="transactions-total"') == 1  # no duplicate on the full page
    assert "hx-swap-oob" not in full.split('id="transactions-total"')[1].split(">")[0]

    partial = client.get("/transactions/?search=market", headers=HTMX).text
    oob = re.search(r'<p id="transactions-total" hx-swap-oob="true"[^>]*>\s*(\d+) total transactions', partial)
    assert oob, partial[-400:]
    unfiltered = int(re.search(r"(\d+) total transactions", full).group(1))
    assert int(oob.group(1)) < unfiltered
    # A top-level sibling after the swapped container, not inside it. (The
    # filter form, also out-of-band since UI-3, follows it.)
    content_end = partial.index('<p id="transactions-total"')
    assert partial[:content_end].count("<div") == partial[:content_end].count("</div>")

    restore = client.get("/transactions/", headers={**HTMX, "HX-History-Restore-Request": "true"}).text
    assert "<html" in restore.lower() and "hx-swap-oob" not in restore


def test_ui23_older_month_is_selected_in_the_reports_picker(client):  # noqa: F811
    # Since UI-40 the picker is a month input showing whatever month the page shows.
    html = client.get("/reports/?year=2020&month=3").text
    assert re.findall(r'<input type="month" name="period" value="([\d-]+)"', html) == ["2020-03"]
    assert "March 2020" in html


def test_ui24_rule_changes_update_the_category_badge(client):  # noqa: F811
    groceries = IDS["groceries"]
    badge = re.compile(rf'<span id="rule-count-{groceries}" hx-swap-oob="true"[^>]*>(\d+) rules?</span>')
    page = client.get("/categories/").text
    before = int(re.search(rf'<span id="rule-count-{groceries}"[^>]*>(\d+) rules?</span>', page).group(1))

    created = client.post(f"/categories/{groceries}/rules", data={"pattern": "ui24 test"}, headers=HTMX)
    assert created.status_code == 200
    assert int(badge.search(created.text).group(1)) == before + 1

    new_ids = set(re.findall(rf"/categories/{groceries}/rules/([0-9a-f-]{{36}})/edit", created.text))
    new_ids.discard(str(IDS["rule"]))
    assert len(new_ids) == 1
    deleted = client.delete(f"/categories/{groceries}/rules/{new_ids.pop()}", headers=HTMX)
    assert deleted.status_code == 200
    assert int(badge.search(deleted.text).group(1)) == before


def test_ui37_show_transactions_toggle_doesnt_reload(client):  # noqa: F811
    from app.database import get_db
    from app.models import Account

    async def shown():
        agen = client.app.dependency_overrides[get_db]()
        db = await agen.__anext__()
        try:
            return await db.scalar(select(Account.show_transactions).where(Account.id == IDS["checking"]))
        finally:
            await agen.aclose()

    url = f"/accounts/{IDS['checking']}/toggle-show-transactions"
    start = asyncio.run(shown())

    # The toggle posts the state it shows; an unchecked box sends no "show".
    off = client.post(url, data={"explicit": "1"}, headers=HTMX)
    assert off.status_code == 204 and "HX-Refresh" not in off.headers
    assert asyncio.run(shown()) is False
    # Sending the same state again (e.g. after a dropped request) doesn't flip it back.
    client.post(url, data={"explicit": "1"}, headers=HTMX)
    assert asyncio.run(shown()) is False
    client.post(url, data={"explicit": "1", "show": "true"}, headers=HTMX)
    client.post(url, data={"explicit": "1", "show": "true"}, headers=HTMX)
    assert asyncio.run(shown()) is True

    # A page cached before this change posts nothing and still flips.
    client.post(url, headers=HTMX)
    assert asyncio.run(shown()) is False
    client.post(url, data={"explicit": "1", "show": "true" if start else ""}, headers=HTMX)
    assert asyncio.run(shown()) is start

    page = client.get("/accounts/").text
    toggle = page[page.index(url):].split(">", 1)[0]
    assert """hx-vals='{"explicit": "1"}'""" in toggle and "hx-on::response-error" in toggle
