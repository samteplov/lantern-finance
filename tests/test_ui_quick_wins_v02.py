"""UI quick wins for v0.2 (ROADMAP UI-6, UI-14, UI-28, UI-31, UI-32, UI-33,
UI-34, UI-35, UI-36, UI-39)."""
import csv
import io
import re
from datetime import datetime, timedelta, timezone
from unittest import mock

import pytest

from app import timeutils
from app.timeutils import describe_utc_time
from tests.seed_data import IDS
from tests.test_page_smoke import client, smoke_app  # noqa: F401 (fixtures)
from tests.test_ui_bugs_v02 import ORIGIN, with_db, _dialect

HX = {"HX-Request": "true"}


def connect_simplefin(client):  # noqa: F811
    """Settings shows Sync/Disconnect and the last sync only once connected."""
    from sqlalchemy import select

    from app.models import AppSettings

    async def store(db):
        existing = (await db.execute(select(AppSettings).where(AppSettings.key == "simplefin_access_url"))).scalar()
        if existing is None:
            db.add(AppSettings(key="simplefin_access_url", value="not-a-real-token"))
            await db.commit()
    with_db(client, store)


# ---- UI-6: confirmations

def test_ui6_destructive_actions_ask_first(client):  # noqa: F811
    connect_simplefin(client)
    settings = client.get("/settings").text
    assert re.search(r'action="/settings/simplefin/disconnect"[^>]*onsubmit="return confirm\(', settings)
    categories = client.get("/categories").text
    reapply = re.search(r'<button[^>]*hx-post="/categories/recategorize-all".*?</button>', categories, re.S).group(0)
    assert "hx-confirm=" in reapply and "hx-disabled-elt" in reapply and "hx-indicator" in reapply
    forecast = client.get("/forecast").text
    assert re.search(r'action="/forecast/events/[^"]+/delete" onsubmit="return confirm\(', forecast)
    from tests.test_page_smoke import TODAY
    last_month = (TODAY.replace(day=1) - timedelta(days=1))  # the seeded receipt's month
    detail = client.get(f"/properties/{IDS['property']}",
                        params={"year": last_month.year, "month": last_month.month}).text
    # hx-confirm since UI-42 boosted the rental section's forms.
    assert re.search(r'/receipts/[^"]+/delete" hx-confirm="Delete the receipt ', detail)


def test_ui6_confirm_text_is_escaped_for_the_attribute(client):  # noqa: F811
    from app.models import RecurringCashFlow

    async def add(db):
        db.add(RecurringCashFlow(account_id=IDS["checking"], name='Rent "June" & <b>', amount=-5,
                                 frequency="monthly", next_date=timeutils.local_today()))
        await db.commit()
    with_db(client, add)
    html = client.get("/forecast").text
    attr = next(a for a in re.findall(r'onsubmit="([^"]*)"', html) if "June" in a)
    assert "<" not in attr and "&#34;" in attr  # quotes can't end the attribute early
    import html as htmllib
    import json
    js = htmllib.unescape(attr)  # what the browser runs
    message = json.loads(re.match(r"return confirm\((.*)\);$", js).group(1))
    assert message == 'Delete the forecast event \u201cRent "June" & <b>\u201d?'


# ---- UI-31: stats stack on phones

@pytest.mark.parametrize("path", ["/budgets", "/properties", "/reports/net-worth"])
def test_ui31_stat_rows_stack_on_phones(client, path):  # noqa: F811
    html = client.get(path).text
    assert 'class="stats stats-vertical sm:stats-horizontal' in html
    assert 'class="stats shadow' not in html


# ---- UI-32: drilldown containers open their dialog

def test_ui32_drilldown_containers_name_their_dialog(client):  # noqa: F811
    html = client.get("/reports/").text
    assert 'id="report-drilldown-content" data-modal-content="report-drilldown-modal"' in html
    assert "js/drilldown-modal.js" in html


# ---- UI-33: the export follows the filters

def export_rows(client, url):  # noqa: F811
    response = client.get(url)
    assert response.status_code == 200
    return [row[2] for row in list(csv.reader(io.StringIO(response.text)))[1:]]


def test_ui33_export_link_carries_the_filters(client):  # noqa: F811
    html = client.get("/transactions", params={"search": "market", "amount_type": "expenses"}).text
    href = re.search(r'id="transactions-export" href="([^"]+)"', html).group(1).replace("&amp;", "&")
    assert "search=market" in href and "amount_type=expenses" in href
    rows = export_rows(client, href)
    assert "Farmers Market" in rows and "Market refund" not in rows  # money out only
    assert all("market" in row.lower() for row in rows)
    assert "Payroll" not in rows


def test_ui33_export_filters_by_category_and_transfer(client):  # noqa: F811
    rows = export_rows(client, f"/reports/export/transactions?category_id={IDS['groceries']}&transfer=exclude")
    assert "Farmers Market" in rows and "VENMO *DINNER" not in rows and "Payroll" not in rows
    assert "Hidden purchase" in rows  # the export still includes hidden rows (B-21)
    assert "Unknown merchant" in export_rows(client, "/reports/export/transactions?category_id=uncategorized")


def test_ui33_export_link_follows_a_filter_form_submit(client):  # noqa: F811
    # The form's own submit doesn't replace the form (it would drop focus), so
    # the link comes out-of-band on its own.
    html = client.get("/transactions", params={"search": "market"},
                      headers={**HX, "HX-Trigger": "transactions-filter-form"}).text
    link = re.search(r'<a id="transactions-export" href="([^"]+)"[^>]*hx-swap-oob="true"', html)
    assert link and "search=market" in link.group(1)
    assert 'id="transactions-filters"' not in html
    # Pagination/quick filters replace the whole form, which has the link in it (once).
    other = client.get("/transactions", params={"search": "market"}, headers=HX).text
    assert other.count('id="transactions-export"') == 1


def test_ui33_bad_filter_values_are_ignored_like_the_list(client):  # noqa: F811
    everything = export_rows(client, "/reports/export/transactions")
    assert export_rows(client, "/reports/export/transactions?category_id=nope&transfer=x&amount_type=y") == everything
    html = client.get("/transactions", params={"account_id": "not-a-uuid"}).text
    href = re.search(r'id="transactions-export" href="([^"]+)"', html).group(1)
    assert "account_id" not in href  # the export would 422 on it
    assert client.get(href.replace("&amp;", "&")).status_code == 200


# ---- UI-34: account page layout

def test_ui34_danger_zone_is_last_and_view_all_links_transactions(client):  # noqa: F811
    html = client.get(f"/accounts/{IDS['old_card']}").text
    assert html.index("Recent Transactions") < html.index("Danger zone") < html.index("Delete Account")
    # old_card is disabled, and the Transactions list leaves disabled accounts out.
    assert "View all transactions" not in html
    active = client.get(f"/accounts/{IDS['credit']}").text
    assert f'href="/transactions?account_id={IDS["credit"]}"' in active


# ---- UI-35: navigation shortcuts

def test_ui35_category_counts_link_to_their_transactions(client):  # noqa: F811
    html = client.get("/categories").text
    link = re.search(rf'href="/transactions\?category_id={IDS["groceries"]}"[^>]*>(\d+)</a>', html)
    assert link
    listed = client.get("/transactions", params={"category_id": str(IDS["groceries"])}).text
    total = int(re.search(r"(\d+) total transactions", listed).group(1))
    assert int(link.group(1)) == total  # the disabled card's purchase isn't counted


def test_ui32_no_page_reopens_the_dialog_after_loading():
    import pathlib
    files = list(pathlib.Path("app/templates").rglob("*.html")) + list(pathlib.Path("app/static/js").glob("*.js"))
    offenders = [str(f) for f in files
                 if re.search(r"afterSwap.{0,300}drilldown-modal.{0,100}showModal", f.read_text(), re.S)]
    assert offenders == []  # drilldown-modal.js opens it; a second open re-pops a closed dialog


def test_ui35_unbudgeted_rows_offer_a_budget(client):  # noqa: F811
    from tests.test_page_smoke import TODAY
    last_month = TODAY.replace(day=1) - timedelta(days=1)  # Plumber, in unbudgeted Repairs
    html = client.get("/budgets", params={"period": f"{last_month:%Y-%m}"}).text
    assert "Unbudgeted Spending" in html
    assert re.search(r'data-budget-category="[0-9a-f-]{36}"', html)
    assert 'id="budget-category"' in html and 'id="budget-amount"' in html


def test_ui35_holdings_back_goes_to_investments(client):  # noqa: F811
    html = client.get(f"/holdings/account/{IDS['brokerage']}").text
    assert re.search(r'<a href="/investments" class="btn btn-ghost btn-sm">', html)


# ---- UI-36: last sync in local time

def test_ui36_describe_utc_time_uses_the_household_zone():
    now = datetime(2026, 12, 27, 20, 0, tzinfo=timezone.utc)
    stored = (now - timedelta(hours=2)).replace(tzinfo=None).isoformat()
    timeutils.set_app_timezone("America/New_York")
    try:
        with mock.patch.object(timeutils, "datetime", wraps=datetime) as frozen:
            frozen.now.side_effect = lambda tz=None: now if tz else now.replace(tzinfo=None)
            assert describe_utc_time(stored) == "Dec 27, 1:00 PM (2 hours ago)"
            assert describe_utc_time(now.replace(tzinfo=None) - timedelta(seconds=20)) .endswith("(just now)")
            assert describe_utc_time("2025-06-01T12:00:00").startswith("Jun 1, 2025, 8:00 AM (")
    finally:
        timeutils.set_app_timezone(None)
    assert describe_utc_time(None) is None and describe_utc_time("") is None
    assert describe_utc_time("garbage") == "garbage"


def test_ui36_settings_and_dashboard_show_local_time(client):  # noqa: F811
    from app.models import AppSettings

    stamp = (timeutils.utcnow() - timedelta(hours=3)).isoformat()

    async def store(db):
        db.add(AppSettings(key="last_sync_time", value=stamp))
        await db.commit()
    with_db(client, store)
    connect_simplefin(client)
    settings = client.get("/settings").text
    assert stamp not in settings and "(3 hours ago)" in settings
    if with_db(client, _dialect) == "postgresql":  # the dashboard uses date_trunc
        assert "Last synced" in client.get("/").text


# ---- UI-39: polish

def test_ui39_forecast_fields_have_labels_and_plan_has_no_dev_copy(client):  # noqa: F811
    forecast = client.get("/forecast").text
    for label in ("Name", "Amount (+ in, &minus; out)", "Frequency", "Next date", "Account"):
        assert f'<span class="label-text text-sm mb-1">{label}</span>' in forecast
    assert "Phase 1" not in client.get("/plan").text


def test_ui39_modal_close_buttons_have_names(client):  # noqa: F811
    html = client.get("/reports/").text
    assert re.search(r'btn-circle btn-ghost absolute right-2 top-2" aria-label="Close">', html)


# ---- UI-28: dead endpoints

def test_ui28_old_monthly_report_redirects(client):  # noqa: F811
    response = client.get("/reports/monthly?year=2026&month=3", follow_redirects=False)
    assert response.status_code == 303 and response.headers["location"] == "/reports/?year=2026&month=3"
    bare = client.get("/reports/monthly", follow_redirects=False)
    assert bare.status_code == 303 and bare.headers["location"] == "/reports/"


@pytest.mark.parametrize("path", ["/partials/balances", "/partials/recent-transactions"])
def test_ui28_unused_partials_are_gone(client, path):  # noqa: F811
    assert client.get(path).status_code == 404


# ---- UI-14: success messages

def test_ui14_a_saved_budget_says_so_once(client):  # noqa: F811
    response = client.post("/budgets", data={"category_id": str(IDS["groceries"]), "monthly_amount": "610"},
                           headers=ORIGIN)
    assert response.headers.get("HX-Refresh") == "true"
    first = client.get("/budgets").text
    assert 'id="flash-toast"' in first and "Budget saved." in first
    assert 'id="flash-toast"' not in client.get("/budgets").text  # shown once


def test_ui14_redirecting_actions_flash_too(client):  # noqa: F811
    connect_simplefin(client)
    response = client.post("/settings/simplefin/disconnect", headers=ORIGIN)
    assert response.status_code == 200  # followed the 303 to /settings
    assert "SimpleFIN disconnected." in response.text
    # Disconnecting again has nothing to report.
    assert 'id="flash-toast"' not in client.post("/settings/simplefin/disconnect", headers=ORIGIN).text
    response = client.post("/settings/timezone", data={"timezone": "America/New_York"}, headers=ORIGIN)
    assert response.headers.get("HX-Refresh") == "true"
    assert "Time zone set to America/New_York." in client.get("/settings").text
    client.post("/settings/timezone", data={"timezone": "__unset__"}, headers=ORIGIN)
    client.get("/settings")  # consume the message


def test_ui14_message_survives_partial_requests_and_skips_the_session(client):  # noqa: F811
    response = client.post("/budgets", data={"category_id": str(IDS["groceries"]), "monthly_amount": "620"},
                           headers=ORIGIN)
    set_cookies = response.headers.get_list("set-cookie")
    assert any(c.startswith("ft_flash=") for c in set_cookies)
    # The login session isn't re-signed, so SESSION_MAX_AGE_DAYS still counts from login.
    assert not any(c.startswith("session=") for c in set_cookies)
    # An HTMX fragment in between doesn't use up the message...
    assert 'id="flash-toast"' not in client.get("/transactions", headers=HX).text
    # ...the next full page shows it, and clears the cookie.
    page = client.get("/budgets")
    assert "Budget saved." in page.text
    assert any(c.startswith("ft_flash=;") for c in page.headers.get_list("set-cookie"))


def test_ui14_forged_messages_are_ignored(client):  # noqa: F811
    client.cookies.set("ft_flash", "not-signed", domain="testserver.local")
    page = client.get("/budgets/")
    assert 'id="flash-toast"' not in page.text  # unsigned: ignored
    assert any(c.startswith("ft_flash=;") for c in page.headers.get_list("set-cookie"))  # and cleared
    client.cookies.delete("ft_flash", domain="testserver.local")


def test_ui14_message_text_is_escaped(client):  # noqa: F811
    from sqlalchemy import update

    from app.models import Account

    async def rename(db):
        await db.execute(update(Account).where(Account.id == IDS["credit"]).values(name="<script>x</script>"))
        await db.commit()
    with_db(client, rename)
    merged = client.post(f"/accounts/{IDS['old_card']}/merge", data={"target_account_id": str(IDS["credit"])},
                         headers=ORIGIN, follow_redirects=False)
    assert merged.status_code == 303, merged.text
    page = client.get(merged.headers["location"]).text
    toast = page.split('id="flash-toast"')[1].split("</div>")[0]
    assert "Merged into &lt;script&gt;x&lt;/script&gt;." in toast


def test_ui14_helpers_without_the_middleware_do_nothing():
    from types import SimpleNamespace

    from app.flash import flash, pop_flash
    flash(None, "x")
    flash(SimpleNamespace(scope={"state": {}}), "x")
    assert pop_flash(None) is None and pop_flash(SimpleNamespace()) is None
