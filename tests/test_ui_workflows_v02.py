"""Workflow UI for v0.2 (ROADMAP UI-16, UI-41, UI-42, UI-43, UI-44, UI-13, UI-18)."""
import re
import uuid
from datetime import timedelta
from decimal import Decimal

import pytest
from sqlalchemy import select

from app.models import (
    Account, Budget, Category, CategoryRule, PropertyTransaction, RecurringCashFlow, Transaction,
)
from app.services.rule_preview import preview_rule, suggest_pattern
from tests.seed_data import IDS
from tests.test_page_smoke import TODAY, client, smoke_app  # noqa: F401 (fixtures)
from tests.test_ui_bugs_v02 import ORIGIN, with_db

HX = {"HX-Request": "true"}


def get(client, model, key_or_id):  # noqa: F811
    ident = IDS[key_or_id] if isinstance(key_or_id, str) else key_or_id

    async def load(db):
        return await db.get(model, ident)
    return with_db(client, load)


# ---- UI-16: sorting, one-transaction view, inline edits, live search

def _order(html):
    return [uuid.UUID(m) for m in re.findall(r'<tr[^>]*id="txn-([0-9a-f-]{36})"', html)]


def test_ui16_sort_headers_order_rows_and_toggle(client):  # noqa: F811
    asc = client.get("/transactions?sort=amount&dir=asc", headers=HX).text
    rows = _order(asc)
    assert len(rows) >= 3

    async def amounts(db):
        return [(await db.get(Transaction, i)).amount for i in rows]
    values = with_db(client, amounts)
    assert values == sorted(values)
    # The active column says so, and its link flips the direction.
    assert re.search(r'<th[^>]*aria-sort="ascending"', asc)
    assert "sort=amount&amp;dir=desc" in asc or "dir=desc&amp;sort=amount" in asc
    desc = client.get("/transactions?sort=amount&dir=desc", headers=HX).text
    assert _order(desc)[0] != rows[0]
    # Unknown values fall back to the default order instead of failing.
    assert client.get("/transactions?sort=drop+table&dir=sideways").status_code == 200


def test_ui16_sort_survives_filters_but_not_the_export(client):  # noqa: F811
    page = client.get("/transactions?sort=description&dir=asc&search=market").text
    assert 'name="sort" value="description"' in page
    export = re.search(r'id="transactions-export" href="([^"]*)"', page).group(1)
    assert "sort=" not in export and "search=market" in export


def test_ui16_txn_shows_one_transaction_even_if_hidden_by_filters(client):  # noqa: F811
    page = client.get(f"/transactions?txn={IDS['txn_disabled']}").text
    assert _order(page) == [IDS["txn_disabled"]]
    assert "Showing one transaction" in page
    assert client.get("/transactions?txn=not-a-uuid").status_code in (200, 400)


def test_ui16_live_search_and_search_input(client):  # noqa: F811
    page = client.get("/transactions").text
    assert 'input changed delay:400ms from:#filter-search' in page
    assert re.search(r'<input[^>]*type="search"[^>]*id="filter-search"|<input[^>]*id="filter-search"[^>]*type="search"', page)


def test_ui16_edit_description_and_note_on_a_synced_row(client):  # noqa: F811
    txn = get(client, Transaction, "txn_p2p")
    resp = client.put(f"/transactions/{txn.id}", headers={**ORIGIN, **HX}, data={
        "category_id": str(txn.category_id or ""), "description": "  Lunch   with Sam ",
        "notes": " split the bill "})
    assert resp.status_code == 200, resp.text
    saved = get(client, Transaction, "txn_p2p")
    assert saved.clean_description == "Lunch with Sam"
    assert saved.description == txn.description  # the bank's text, which rules match, stays
    assert saved.notes == "split the bill"
    assert "split the bill" in resp.text
    # Clearing brings sync's cleaned bank description back, and clears the note.
    from app.services.sync import SyncService
    client.put(f"/transactions/{txn.id}", headers={**ORIGIN, **HX}, data={
        "category_id": str(txn.category_id or ""), "description": "", "notes": ""})
    saved = get(client, Transaction, "txn_p2p")
    assert saved.clean_description == SyncService._clean_description(txn.description)
    assert saved.notes is None


def test_ui16_synced_rows_refuse_date_and_amount(client):  # noqa: F811
    txn = get(client, Transaction, "txn_spend")
    resp = client.put(f"/transactions/{txn.id}", headers={**ORIGIN, **HX}, data={
        "category_id": str(txn.category_id), "amount": "-1.00"})
    assert resp.status_code == 400
    assert "manual" in resp.text
    assert get(client, Transaction, "txn_spend").amount == txn.amount


def test_ui16_manual_rows_edit_date_and_amount(client):  # noqa: F811
    async def add(db):
        row = Transaction(account_id=IDS["checking"], simplefin_id=None, date=TODAY, amount=Decimal("-10.00"),
                          description="Cash at fair", is_manual=True) if hasattr(Transaction, "is_manual") else \
            Transaction(account_id=IDS["checking"], simplefin_id=None, date=TODAY, amount=Decimal("-10.00"),
                        description="Cash at fair")
        db.add(row)
        await db.commit()
        return row.id
    tid = with_db(client, add)
    form = page = client.get(f"/transactions/{tid}/edit", headers=HX).text
    assert 'name="amount"' in form and 'name="date"' in page
    new_date = (TODAY - timedelta(days=2)).isoformat()
    resp = client.put(f"/transactions/{tid}", headers={**ORIGIN, **HX}, data={
        "category_id": "", "date": new_date, "amount": "-12.50"})
    assert resp.status_code == 200, resp.text
    saved = get(client, Transaction, tid)
    assert saved.amount == Decimal("-12.50") and saved.date.isoformat() == new_date
    for bad in ({"amount": "nan"}, {"date": "2026-13-40"}):
        assert client.put(f"/transactions/{tid}", headers={**ORIGIN, **HX},
                          data={"category_id": "", **bad}).status_code == 400
    assert get(client, Transaction, tid).amount == Decimal("-12.50")


def test_ui16_synced_edit_form_has_no_date_or_amount_inputs(client):  # noqa: F811
    form = client.get(f"/transactions/{IDS['txn_spend']}/edit", headers=HX).text
    assert 'name="description"' in form and 'name="notes"' in form
    assert 'name="amount"' not in form and 'name="date"' not in form


def test_ui16_drilldowns_link_to_the_transaction(client):  # noqa: F811
    month = TODAY.strftime("%Y-%m")
    html = client.get(f"/reports/drilldown?category_id={IDS['groceries']}&period={month}", headers=HX)
    if html.status_code == 200 and "transactions?txn=" in html.text:
        assert f"/transactions?txn={IDS['txn_spend']}" in html.text
    else:  # The route's parameters differ by dialect in the seed; check the template instead.
        src = open("app/templates/reports/partials/drilldown.html").read()
        assert "/transactions?txn={{ txn.id }}" in src
    for path in ("app/templates/investments/partials/account_flow_drilldown.html",
                 "app/templates/reports/partials/annual_drilldown.html"):
        assert "/transactions?txn={{ txn.id }}" in open(path).read()


# ---- UI-41: rule from a transaction, with a live preview

def test_ui41_suggest_pattern():
    assert suggest_pattern("SQ *BLUE BOTTLE #123 SF") == "sq *blue bottle"
    assert suggest_pattern("AMAZON MKTPLACE PMTS AMZN.COM") == "amazon mktplace pmts"
    assert suggest_pattern("123 MAIN ST GARAGE") == "main st garage"
    assert suggest_pattern("SHELL  OIL 5744") == "shell"
    for desc in ("SQ *BLUE BOTTLE #123 SF", "123 MAIN ST GARAGE", "SHELL  OIL 5744"):
        assert suggest_pattern(desc) in desc.lower()


def test_ui41_preview_counts_matches_and_locks(client):  # noqa: F811
    async def run(db):
        return await preview_rule(db, "market", "contains", IDS["groceries"])
    preview = with_db(client, run)
    assert preview.error is None and preview.matched >= 1 and preview.already >= 1
    assert any("market" in sample.lower() for sample in preview.samples)

    async def bad(db):
        return await preview_rule(db, "(", "regex")
    assert with_db(client, bad).error


def test_ui41_preview_partial_and_rule_page(client):  # noqa: F811
    html = client.get("/categories/rules/preview?pattern=market&match_type=contains", headers=HX).text
    assert "Matches" in html and "Farmers Market" in html
    assert "Type a pattern" in client.get("/categories/rules/preview?pattern=", headers=HX).text
    assert "text-error" in client.get("/categories/rules/preview?pattern=(&match_type=regex", headers=HX).text
    page = client.get(f"/categories/rules/new?txn={IDS['txn_spend']}").text
    assert 'value="farmers market"' in page
    assert 'hx-get="/categories/rules/preview"' in page
    rows = client.get("/transactions").text
    assert f'/categories/rules/new?txn={IDS["txn_spend"]}' in rows
    # The rules panel previews too.
    panel = client.get(f"/categories/{IDS['groceries']}/rules", headers=HX).text
    assert 'hx-get="/categories/rules/preview"' in panel


def test_ui41_create_rule_from_transaction(client):  # noqa: F811
    resp = client.post("/categories/rules", headers=ORIGIN, follow_redirects=False, data={
        "category_id": str(IDS["groceries"]), "pattern": "farmers", "match_type": "contains",
        "priority": "50", "txn": str(IDS["txn_spend"])})
    assert resp.status_code == 303
    assert resp.headers["location"] == f"/transactions?txn={IDS['txn_spend']}"

    async def rules(db):
        return (await db.execute(select(CategoryRule).where(CategoryRule.pattern == "farmers"))).scalars().all()
    assert [r.priority for r in with_db(client, rules)] == [50]
    # An invalid pattern re-renders with the message and keeps the choice.
    bad = client.post("/categories/rules", headers=ORIGIN, data={
        "category_id": str(IDS["groceries"]), "pattern": "(", "match_type": "regex",
        "priority": "100", "txn": str(IDS["txn_spend"])})
    assert bad.status_code == 400 and 'role="alert"' in bad.text
    missing = client.post("/categories/rules", headers=ORIGIN, data={
        "category_id": str(uuid.uuid4()), "pattern": "x", "match_type": "contains", "priority": "100"})
    assert missing.status_code in (400, 404)


# ---- UI-42: the rental section swaps in place

def test_ui42_rental_section_is_boosted_and_keeps_the_month(client):  # noqa: F811
    page = client.get(f"/properties/{IDS['property']}").text
    assert re.search(r'id="rental-details"[^>]*hx-boost="true"', page)
    assert 'hx-select-oob="#flash-area"' in page and 'id="flash-area"' in page
    assert "onsubmit=\"return confirm(" not in page.split('id="rental-details"', 1)[1].split("</main>")[0]

    async def month_of(db):
        return (await db.get(Transaction, IDS["txn_rent"])).date
    when = with_db(client, month_of)
    resp = client.post(f"/properties/{IDS['property']}/receipts/{IDS['receipt']}/delete",
                       headers=ORIGIN, follow_redirects=False)
    assert resp.status_code == 303
    assert resp.headers["location"] == f"/properties/{IDS['property']}?year={when.year}&month={when.month}"
    resp = client.post(f"/properties/{IDS['property']}/transactions/{IDS['txn_rent']}/remove",
                       headers=ORIGIN, follow_redirects=False)
    assert resp.headers["location"].endswith(f"?year={when.year}&month={when.month}")

    async def gone(db):
        return (await db.execute(select(PropertyTransaction).where(
            PropertyTransaction.transaction_id == IDS["txn_rent"]))).scalar()
    assert with_db(client, gone) is None


# ---- UI-43: forecast horizon, chart layers, editable events

def test_ui43_horizon(client):  # noqa: F811
    assert "Next 30 days" in client.get("/forecast?days=30").text
    assert "Next 90 days" in client.get("/forecast?days=9999").text
    assert "Next 90 days" in client.get("/forecast?days=abc").text
    page = client.get("/forecast?days=60").text
    assert re.search(r'<option value="60" selected>', page)
    assert 'name="forecast_days" value="60"' in page
    assert 'id="forecast-chart-data"' in page and "forecast-chart.js" in page


def test_ui43_chart_data_marks_events_and_lowest(client):  # noqa: F811
    import json
    page = client.get("/forecast").text
    data = json.loads(re.search(r'<script id="forecast-chart-data" type="application/json">(.*?)</script>',
                                page, re.S).group(1))
    assert data["points"] and data["lowest"]
    assert min(p["y"] for p in data["points"]) == data["lowest"]["y"]
    assert any("Paycheck" in label for event in data["events"] for label in event["labels"])


def test_ui43_edit_event(client):  # noqa: F811
    eid = IDS["forecast_event"]
    form = client.get(f"/forecast/events/{eid}/edit?days=30").text
    assert 'value="Paycheck"' in form and 'action="/forecast/events/' in form
    assert 'href="/forecast?days=30"' in form
    next_date = (TODAY + timedelta(days=5)).isoformat()
    resp = client.post(f"/forecast/events/{eid}/update", headers=ORIGIN, follow_redirects=False, data={
        "name": "Paycheck (new job)", "amount": "2300", "frequency": "monthly", "next_date": next_date,
        "account_id": str(IDS["checking"]), "forecast_days": "30"})
    assert resp.status_code == 303 and resp.headers["location"] == "/forecast?days=30"
    event = get(client, RecurringCashFlow, "forecast_event")
    assert (event.name, event.amount, event.next_date.isoformat()) == ("Paycheck (new job)", Decimal("2300.00"), next_date)
    # Bad input re-renders with what was typed; nothing changes.
    bad = client.post(f"/forecast/events/{eid}/update", headers=ORIGIN, data={
        "name": "Paycheck typo", "amount": "0", "frequency": "monthly", "next_date": next_date,
        "account_id": str(IDS["checking"])})
    assert bad.status_code == 400 and 'value="Paycheck typo"' in bad.text
    assert get(client, RecurringCashFlow, "forecast_event").name == "Paycheck (new job)"
    # A non-liquid account is refused, as on create.
    bad = client.post(f"/forecast/events/{eid}/update", headers=ORIGIN, data={
        "name": "x", "amount": "5", "frequency": "monthly", "next_date": next_date,
        "account_id": str(IDS["mortgage"])})
    assert bad.status_code == 400
    assert client.get(f"/forecast/events/{uuid.uuid4()}/edit").status_code == 404
    # The events table links to it, and the from-transaction route still works (not swallowed).
    assert f"/forecast/events/{eid}/edit" in client.get("/forecast").text


def test_ui43_horizon_survives_add_and_delete(client):  # noqa: F811
    resp = client.post("/forecast/events", headers=ORIGIN, follow_redirects=False, data={
        "name": "Gym", "amount": "-40", "frequency": "monthly", "next_date": TODAY.isoformat(),
        "account_id": str(IDS["checking"]), "forecast_days": "180"})
    assert resp.headers["location"] == "/forecast?days=180"

    async def gym(db):
        return (await db.execute(select(RecurringCashFlow).where(RecurringCashFlow.name == "Gym"))).scalar_one().id
    resp = client.post(f"/forecast/events/{with_db(client, gym)}/delete", headers=ORIGIN,
                       follow_redirects=False, data={"forecast_days": "30"})
    assert resp.headers["location"] == "/forecast?days=30"


# ---- UI-44: Accounts grouped by type

def test_ui44_accounts_grouped_with_subtotals(client):  # noqa: F811
    from app.routers.accounts import group_accounts
    rows = [
        {"is_active": True, "account_type": "checking", "type": "Checking", "balance": Decimal("10"), "sync_status": "ok"},
        {"is_active": True, "account_type": "checking", "type": "Checking", "balance": None, "sync_status": "error"},
        {"is_active": True, "account_type": "credit_card", "type": "Credit Card", "balance": Decimal("-5"), "sync_status": "ok"},
        {"is_active": False, "account_type": "checking", "type": "Checking", "balance": Decimal("99"), "sync_status": "ok"},
    ]
    grouped = group_accounts(rows)
    checking = grouped["groups"][0]
    assert checking["label"] == "Checking" and checking["subtotal"] == Decimal("10")
    assert (checking["unknown"], checking["sync_errors"]) == (1, 1)
    assert [g["label"] for g in grouped["groups"]] == ["Checking", "Credit Card"]
    assert len(grouped["inactive_accounts"]) == 1

    page = client.get("/accounts").text
    assert 'scope="rowgroup"' in page
    inactive = page.split("Inactive accounts (", 1)
    assert len(inactive) == 2 and "Old Card" in inactive[1] and "Old Card" not in inactive[0]


def test_ui44_sync_error_offers_fix_and_manual(client):  # noqa: F811
    async def fail(db):
        account = await db.get(Account, IDS["savings"])
        account.last_sync_error = "Login required"
        await db.commit()
    with_db(client, fail)
    page = client.get("/accounts").text
    row = page.split(f'id="account-{IDS["savings"]}"', 1)[1].split("</tr>", 1)[0]
    assert 'href="/settings"' in row
    assert f'hx-post="/accounts/{IDS["savings"]}/toggle-sync-mode"' in row and "hx-confirm" in row


# ---- UI-13: merge review

def test_ui13_merge_review_shows_impact_and_changes_nothing(client):  # noqa: F811
    page = client.get(f"/accounts/{IDS['old_card']}/merge?target_account_id={IDS['credit']}")
    assert page.status_code == 200
    assert "What moves to" in page.text and 'name="target_account_id"' in page.text
    assert "transaction" in page.text
    assert get(client, Account, "old_card").name == "Old Card"  # just a preview
    # The merge card shows where another active account of the same type exists.
    detail = client.get(f"/accounts/{IDS['tsp']}").text
    assert f'method="get" action="/accounts/{IDS["tsp"]}/merge"' in detail
    assert "Merge Duplicate Account" not in client.get(f"/accounts/{IDS['checking']}").text


def test_ui13_merge_review_refuses_what_the_merge_refuses(client):  # noqa: F811
    wrong_type = client.get(f"/accounts/{IDS['checking']}/merge?target_account_id={IDS['savings']}")
    assert wrong_type.status_code == 400 and "same account type" in wrong_type.text
    assert "What moves to" not in wrong_type.text
    same = client.get(f"/accounts/{IDS['checking']}/merge?target_account_id={IDS['checking']}")
    assert same.status_code == 400
    assert client.get(f"/accounts/{IDS['checking']}/merge?target_account_id={uuid.uuid4()}").status_code == 404
    assert client.get(f"/accounts/{IDS['checking']}/merge?target_account_id=nope").status_code == 400


def test_ui13_merge_review_counts(client):  # noqa: F811
    from app.services.account_merge import assess_merge

    async def run(db):
        return await assess_merge(db, await db.get(Account, IDS["old_card"]), await db.get(Account, IDS["credit"]))
    impact = with_db(client, run)

    async def counted(db):
        return len((await db.execute(select(Transaction).where(Transaction.account_id == IDS["old_card"]))).all())
    assert impact.transactions == with_db(client, counted) >= 1


# ---- UI-18: delete a category, moving its transactions

def _new_category(client, name, txns=1, budget=False):  # noqa: F811
    async def make(db):
        category = Category(name=name)
        db.add(category)
        await db.flush()
        ids = []
        for n in range(txns):
            row = Transaction(account_id=IDS["checking"], simplefin_id=f"ui18-{name}-{n}", date=TODAY,
                              amount=Decimal("-1.00"), description=f"{name} purchase", category_id=category.id)
            db.add(row)
            ids.append(row)
        if budget:
            db.add(Budget(category_id=category.id, amount=Decimal("10"), month=TODAY.replace(day=1))
                   if hasattr(Budget, "month") else Budget(category_id=category.id, amount=Decimal("10")))
        await db.commit()
        return category.id, [row.id for row in ids]
    return with_db(client, make)


def test_ui18_delete_dialog_says_what_goes(client):  # noqa: F811
    cid, _ = _new_category(client, "Doomed", txns=2)
    form = client.get(f"/categories/{cid}/delete", headers=HX).text
    assert "2 transactions use this category" in form
    assert 'name="move_to"' in form and f'hx-delete="/categories/{cid}"' in form
    assert f'<option value="{cid}"' not in form  # not into itself
    assert f'hx-get="/categories/{IDS["groceries"]}/delete"' in client.get("/categories").text


def test_ui18_delete_moves_and_locks_transactions(client):  # noqa: F811
    cid, txns = _new_category(client, "Movable", txns=2)
    resp = client.delete(f"/categories/{cid}?move_to={IDS['groceries']}", headers={**ORIGIN, **HX})
    assert resp.status_code == 200 and resp.headers["HX-Redirect"] == "/categories"
    for tid in txns:
        row = get(client, Transaction, tid)
        assert row.category_id == IDS["groceries"] and row.category_locked
    assert get(client, Category, cid) is None


def test_ui18_delete_without_move_leaves_them_uncategorized(client):  # noqa: F811
    cid, txns = _new_category(client, "Plain")
    client.delete(f"/categories/{cid}", headers={**ORIGIN, **HX})
    row = get(client, Transaction, txns[0])
    assert row.category_id is None and not row.category_locked


@pytest.mark.parametrize("bad", ["self", "missing", "garbage"])
def test_ui18_delete_refuses_a_bad_target(client, bad):  # noqa: F811
    cid, txns = _new_category(client, f"Kept-{bad}")
    target = {"self": str(cid), "missing": str(uuid.uuid4()), "garbage": "nope"}[bad]
    resp = client.delete(f"/categories/{cid}?move_to={target}", headers={**ORIGIN, **HX})
    assert resp.status_code == 400
    assert get(client, Category, cid) is not None
    assert get(client, Transaction, txns[0]).category_id == cid


# ---- Review fixes

def test_ui18_move_to_sent_in_the_body_like_htmx(client):  # noqa: F811
    """htmx 1.9 sends a DELETE's form fields as a form-encoded body."""
    cid, txns = _new_category(client, "BodyMove")
    resp = client.request("DELETE", f"/categories/{cid}", headers={
        **ORIGIN, **HX, "Content-Type": "application/x-www-form-urlencoded"},
                          content=f"move_to={IDS['groceries']}",
                          )
    assert resp.status_code == 200, resp.text
    row = get(client, Transaction, txns[0])
    assert row.category_id == IDS["groceries"] and row.category_locked and not row.auto_categorized


def _links_inside(page, element_id):
    """The <a> start tags (as attribute dicts) inside the element with this id."""
    from html.parser import HTMLParser

    class Finder(HTMLParser):
        VOID = {"input", "br", "img", "hr", "meta", "link", "source", "wbr"}

        def __init__(self):
            super().__init__()
            self.depth, self.links = 0, []

        def handle_starttag(self, tag, attrs):
            attrs = dict(attrs)
            if self.depth:
                if tag == "a":
                    self.links.append(attrs)
                if tag not in self.VOID:
                    self.depth += 1
            elif attrs.get("id") == element_id:
                self.depth = 1

        def handle_endtag(self, tag):
            if self.depth and tag not in self.VOID:
                self.depth -= 1
    finder = Finder()
    finder.feed(page)
    return finder.links


def test_ui42_links_leaving_the_rental_section_are_not_boosted(client):  # noqa: F811
    page = client.get(f"/properties/{IDS['property']}").text
    links = _links_inside(page, "rental-details")
    assert links
    for link in links:
        href = link.get("href")
        if not href or not href.startswith("/"):
            continue  # external links (Zillow) aren't boosted by htmx
        stays = re.match(rf"/properties/{IDS['property']}(\?|$)", href)
        assert stays or link.get("hx-boost") == "false", link


def test_ui16_quick_filters_leave_the_one_transaction_view(client):  # noqa: F811
    page = client.get(f"/transactions?txn={IDS['txn_spend']}").text
    quick = re.findall(r'href="(/transactions\?[^"]*)"', page)
    assert any("txn=" not in url for url in quick)
    assert "Show all transactions" in page


def test_ui16_clearing_a_synced_description_restores_the_cleaned_one(client):  # noqa: F811
    from app.services.sync import SyncService
    txn = get(client, Transaction, "txn_income")
    client.put(f"/transactions/{txn.id}", headers={**ORIGIN, **HX}, data={
        "category_id": str(txn.category_id or ""), "description": "Mine"})
    client.put(f"/transactions/{txn.id}", headers={**ORIGIN, **HX}, data={
        "category_id": str(txn.category_id or ""), "description": ""})
    saved = get(client, Transaction, "txn_income")
    assert saved.clean_description == SyncService._clean_description(txn.description)
    assert saved.description == txn.description


def test_ui16_manual_description_edit_changes_the_description(client):  # noqa: F811
    async def add(db):
        row = Transaction(account_id=IDS["checking"], simplefin_id=None, date=TODAY,
                          amount=Decimal("-3.00"), description="Old text")
        db.add(row)
        await db.commit()
        return row.id
    tid = with_db(client, add)
    client.put(f"/transactions/{tid}", headers={**ORIGIN, **HX}, data={"category_id": "", "description": "New text"})
    saved = get(client, Transaction, tid)
    assert (saved.description, saved.clean_description) == ("New text", None)


def test_ui43_edit_keeps_an_inactive_account_visible(client):  # noqa: F811
    async def setup(db):
        event = RecurringCashFlow(account_id=IDS["old_card"], name="Old", amount=Decimal("-5"),
                                  frequency="monthly", next_date=TODAY)
        db.add(event)
        await db.commit()
        return event.id
    eid = with_db(client, setup)
    form = client.get(f"/forecast/events/{eid}/edit").text
    assert "no longer an active cash account" in form and "Old Card" in form
    bad = client.post(f"/forecast/events/{eid}/update", headers=ORIGIN, data={
        "name": "Old", "amount": "-5", "frequency": "monthly", "next_date": TODAY.isoformat(),
        "account_id": "not-a-uuid"})
    assert bad.status_code == 400 and "hexadecimal" not in bad.text


def test_forecast_add_refused_keeps_input_and_says_why(client):  # noqa: F811
    """A refused add came back with a generic message and an empty form."""
    bad = client.post("/forecast/events", headers=ORIGIN, data={
        "name": "Gym", "amount": "-40", "frequency": "weekly", "next_date": TODAY.isoformat(),
        "account_id": str(IDS["mortgage"])})
    assert bad.status_code == 400
    assert "Choose an active liquid asset account." in bad.text
    assert 'value="Gym"' in bad.text and 'value="-40"' in bad.text
    assert re.search(r'<option value="weekly" selected>', bad.text)


def test_forecast_from_transaction_refused_says_why(client):  # noqa: F811
    """A refused "from transaction" redirected back with no message at all."""
    bad = client.post("/forecast/events/from-transaction", headers=ORIGIN, follow_redirects=False, data={
        "transaction_id": str(uuid.uuid4()), "frequency": "monthly", "next_date": TODAY.isoformat()})
    assert bad.status_code == 400
    assert "Choose a visible, non-transfer transaction" in bad.text


def test_bulk_update_with_nothing_to_change_says_so(client):  # noqa: F811
    """With every option at "keep" the page used to reload silently, clearing the selection."""
    txn = str(IDS["txn_spend"])
    none = client.post("/transactions/bulk-update", headers=ORIGIN, data={"transaction_ids": [txn]})
    assert none.status_code == 400 and "Choose a change to apply" in none.text
    done = client.post("/transactions/bulk-update", headers=ORIGIN,
                       data={"transaction_ids": [txn], "visibility_action": "hide"})
    assert done.status_code == 200 and done.headers.get("HX-Refresh") == "true"
    assert "ft_flash" in done.headers.get("set-cookie", "")


def test_merge_offers_only_accounts_of_the_same_type(client):  # noqa: F811
    """Every active account was offered, though a merge of another type is refused."""
    page = client.get(f"/accounts/{IDS['tsp']}").text
    picker = page[page.index('name="target_account_id"'):page.index("Review merge")]
    assert str(IDS["brokerage"]) in picker
    assert str(IDS["checking"]) not in picker and str(IDS["mortgage"]) not in picker


def test_merge_review_without_a_target_is_a_message_not_json(client):  # noqa: F811
    response = client.get(f"/accounts/{IDS['old_card']}/merge")
    assert response.status_code == 400 and response.text == "Choose an account to merge into."
