"""UI bug batch for v0.2 (ROADMAP UI-1, UI-3, UI-4, UI-5, UI-22, UI-25, UI-26,
UI-30, plus the forecast widget and time zone follow-ups)."""
import asyncio
import re
from datetime import timedelta
from decimal import Decimal
from urllib.parse import parse_qs, urlparse

from sqlalchemy import select, update

from app.database import get_db
from app.models import Account, Budget, Property, PropertyValueHistory
from tests.seed_data import IDS
from tests.test_page_smoke import TODAY, client, smoke_app  # noqa: F401 (fixtures)

ORIGIN = {"Origin": "https://testserver"}
HX = {"HX-Request": "true"}


def with_db(client, fn):
    async def run():
        agen = client.app.dependency_overrides[get_db]()
        db = await agen.__anext__()
        try:
            return await fn(db)
        finally:
            await agen.aclose()
    return asyncio.run(run())


async def _dialect(db):
    return db.bind.dialect.name


def row_html(html, row_id):
    match = re.search(rf'<tr id="{row_id}".*?</tr>', html, re.S)
    assert match, row_id
    return match.group(0)


# ---- UI-1 / UI-26: Accounts rows

def test_ui1_list_row_has_switch_to_manual_and_matches_the_edited_row(client):  # noqa: F811
    async def link(db):
        await db.execute(update(Account).where(Account.id == IDS["checking"]).values(simplefin_id="sf-checking"))
        await db.commit()
    with_db(client, link)
    listed = row_html(client.get("/accounts").text, f"account-{IDS['checking']}")
    assert "Switch to Manual" in listed  # was missing until the row was edited
    form = {"name": "Checking", "account_type": "checking", "asset_class": "other", "is_asset": "true",
            "is_active": "true", "show_transactions": "true", "is_liquid": "true"}
    edited = row_html(client.put(f"/accounts/{IDS['checking']}", data=form, headers=ORIGIN).text,
                      f"account-{IDS['checking']}")
    menu = lambda h: re.findall(r"<li>.*?>\s*([A-Z][^<]*?)\s*<", h, re.S)  # noqa: E731
    assert menu(edited) == menu(listed) and "Switch to Manual" in menu(listed)
    # Same cells too (balance, sync badge), apart from the menu direction.
    cells = lambda h: re.sub(r"\s+", " ", re.sub(r'class="dropdown[^"]*"', "", h))  # noqa: E731
    assert cells(edited) == cells(listed)


def test_ui26_menus_flip_toward_free_space(client):  # noqa: F811
    html = client.get("/accounts").text
    menus = re.findall(r'<div class="dropdown ([^"]*)" data-flip-dropdown>', html)
    assert menus and "dropdown-top" not in menus[0]  # no-JS default for the first rows
    assert "overflow-y-hidden" not in html and "js/dropdown-flip.js" in html
    edited = client.put(f"/accounts/{IDS['savings']}", headers=ORIGIN, data={
        "name": "Savings", "account_type": "savings", "is_asset": "true", "is_active": "true",
        "show_transactions": "true", "is_liquid": "true"}).text
    assert "data-flip-dropdown" in edited  # the swapped-in row is flipped by the script too


# ---- UI-22 / UI-3: Transactions

def test_ui22_list_varies_on_hx_request(client):  # noqa: F811
    assert "HX-Request" in client.get("/transactions").headers.get("vary", "")
    partial = client.get("/transactions", headers=HX)
    assert "HX-Request" in partial.headers.get("vary", "")
    assert "<html" not in partial.text


def quick_links(html):
    return {re.sub(r"\s+", " ", label).strip(): url.replace("&amp;", "&")
            for url, label in re.findall(r'hx-get="(/transactions[^"]*)"[^>]*>\s*([^<]+?)\s*</button>', html)}


def test_ui3_quick_filters_keep_the_other_filters(client):  # noqa: F811
    html = client.get("/transactions", params={"search": "market", "account_id": str(IDS["credit"])},
                      headers=HX).text
    links = quick_links(html)
    expenses = parse_qs(urlparse(links["Expenses"]).query)
    assert expenses == {"search": ["market"], "account_id": [str(IDS["credit"])], "amount_type": ["expenses"]}
    month = parse_qs(urlparse(links["This Month"]).query)
    assert month["search"] == ["market"] and month["start_date"] == [TODAY.replace(day=1).isoformat()]


def test_ui3_quick_filter_toggles_off_only_itself(client):  # noqa: F811
    html = client.get("/transactions", params={"search": "market", "amount_type": "expenses"}, headers=HX).text
    assert parse_qs(urlparse(quick_links(html)["Expenses"]).query) == {"search": ["market"]}


def test_ui3_filter_form_is_refreshed_to_match(client):  # noqa: F811
    html = client.get("/transactions", params={"category_id": "uncategorized", "amount_type": "expenses"},
                      headers=HX).text
    form = re.search(r'<div id="transactions-filters"[^>]*hx-swap-oob="true".*', html, re.S)
    assert form, "the filter form comes back out-of-band"
    assert re.search(r'<option value="uncategorized" selected', form.group(0))
    assert re.search(r'<option value="expenses" selected', form.group(0))


def test_ui3_the_form_that_sent_the_request_is_not_replaced(client):  # noqa: F811
    html = client.get("/transactions", params={"search": "market"},
                      headers={**HX, "HX-Trigger": "transactions-filter-form"}).text
    assert 'id="transactions-filters"' not in html  # keeps focus and anything typed since
    assert 'id="transactions-total" hx-swap-oob' in html


def test_ui2_page_loads_the_bulk_select_script(client):  # noqa: F811
    assert "js/bulk-select.js" in client.get("/transactions").text


# ---- UI-4: Budgets stay on the month being viewed

def test_ui4_budget_actions_refresh_the_current_page(client):  # noqa: F811
    budget_id = with_db(client, lambda db: db.scalar(select(Budget.id)))
    for response in (
        client.post("/budgets", data={"category_id": str(IDS["groceries"]), "monthly_amount": "650"}, headers=ORIGIN),
        client.post(f"/budgets/{budget_id}/update", data={"monthly_amount": "700"}, headers=ORIGIN),
        client.delete(f"/budgets/{budget_id}", headers=ORIGIN),
    ):
        assert response.status_code == 200
        assert response.headers.get("HX-Refresh") == "true" and "HX-Redirect" not in response.headers


# ---- UI-5: Set Link on Payments

def test_ui5_set_link_opens_the_edit_dialog_and_saves_in_place(client):  # noqa: F811
    async def no_link(db):
        await db.execute(update(Account).where(Account.id == IDS["credit"]).values(payment_url=None))
        await db.commit()
    with_db(client, no_link)
    page = client.get("/payments").text
    assert f'hx-get="/accounts/{IDS["credit"]}/edit?after_save=refresh"' in page
    assert 'id="edit-modal"' in page
    form = client.get(f"/accounts/{IDS['credit']}/edit", params={"after_save": "refresh"}).text
    assert 'name="after_save" value="refresh"' in form and 'name="payment_url"' in form
    saved = client.put(f"/accounts/{IDS['credit']}", headers=ORIGIN, data={
        "name": "Card", "account_type": "credit_card", "is_active": "true", "show_transactions": "true",
        "payment_url": "https://bank.example/pay", "after_save": "refresh"})
    assert saved.headers.get("HX-Refresh") == "true"
    url = with_db(client, lambda db: db.scalar(select(Account.payment_url).where(Account.id == IDS["credit"])))
    assert url == "https://bank.example/pay"
    detail = client.get(f"/accounts/{IDS['credit']}").text  # Edit on the account page
    assert f'hx-get="/accounts/{IDS["credit"]}/edit?after_save=refresh"' in detail
    assert detail.count('id="edit-modal"') == 1 and 'id="edit-modal-content"' in detail
    assert "js/account-form.js" in detail


# ---- UI-25 / UI-30: Property value

def test_ui25_value_update_reloads_and_ui30_keeps_one_point_per_day(client):  # noqa: F811
    detail = client.get(f"/properties/{IDS['property']}").text
    assert "input-group" not in detail
    for value in ("500000", "505000"):
        response = client.post(f"/properties/{IDS['property']}/update-value", data={"value": value}, headers=ORIGIN)
        assert response.headers.get("HX-Refresh") == "true"

    async def today_points(db):
        return (await db.scalars(select(PropertyValueHistory.value).where(
            PropertyValueHistory.property_id == IDS["property"],
            PropertyValueHistory.date >= TODAY - timedelta(days=1)))).all()
    assert with_db(client, today_points) == [Decimal("505000.00")]


def test_ui25_listing_refresh_also_reloads(client, monkeypatch):  # noqa: F811
    from app.services.property_valuation import PropertyValuationService, ValueRefreshResult

    async def refreshed(self, property_id):
        prop = await self.db.get(Property, IDS["property"])
        return ValueRefreshResult(updated=True, property=prop, error=None)
    monkeypatch.setattr(PropertyValuationService, "refresh_value_from_url", refreshed)
    response = client.post(f"/properties/{IDS['property']}/refresh-value", headers=ORIGIN)
    assert response.headers.get("HX-Refresh") == "true"


def test_ui30_existing_duplicate_days_show_once(client):  # noqa: F811
    async def duplicates(db):
        day = TODAY - timedelta(days=40)
        for value in ("400000", "410000"):
            db.add(PropertyValueHistory(property_id=IDS["property"], date=day, value=Decimal(value)))
        await db.commit()
        return day
    day = with_db(client, duplicates)
    html = client.get(f"/properties/{IDS['property']}").text
    labels = re.search(r"labels: \[(.*?)\]", html, re.S).group(1)
    assert labels.count(f"'{day.isoformat()}'") == 1


# ---- Follow-ups: forecast widget, time zone reset

def test_dashboard_forecast_widget_shows_stale_balances(client, monkeypatch):  # noqa: F811
    import pytest

    if with_db(client, lambda db: _dialect(db)) != "postgresql":
        pytest.skip("the dashboard uses date_trunc (POSTGRES_ONLY in the smoke test)")
    from app.services.forecast import ForecastService
    real = ForecastService.get_forecast

    async def stale(self, *args, **kwargs):
        result = await real(self, *args, **kwargs)
        result["stale_accounts"] = ["Checking"]
        return result
    monkeypatch.setattr(ForecastService, "get_forecast", stale)
    assert "Balance may be out of date for Checking" in client.get("/").text


def test_time_zone_can_be_unset(client):  # noqa: F811
    from app.timeutils import app_timezone_name
    assert client.post("/settings/timezone", data={"timezone": "America/New_York"}, headers=ORIGIN).status_code == 200
    assert app_timezone_name() == "America/New_York"
    assert "__unset__" in client.get("/settings").text
    response = client.post("/settings/timezone", data={"timezone": "__unset__"}, headers=ORIGIN)
    assert response.headers.get("HX-Refresh") == "true"
    assert app_timezone_name() is None
