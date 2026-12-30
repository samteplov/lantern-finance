"""Performance work for v0.2 (ROADMAP PERF-5, and the PERF-1 follow-up: the
latest-balance query once per dashboard request). Each SQL shortcut is checked
against the Python rules it replaces."""
from contextlib import contextmanager
from datetime import timedelta
from decimal import Decimal

from sqlalchemy import event, select
from sqlalchemy.orm import selectinload

from app.models import PropertyTransaction, Transaction
from app.models.property_transaction import RentalExpenseCategory
from app.services.annual_reports import AnnualReportService
from app.services.calculations import CalculationService
from app.services.rental_reporting import lifetime_totals, performance
from tests.seed_data import IDS
from tests.test_page_smoke import TODAY, client, smoke_app  # noqa: F401 (fixtures)
from tests.test_ui_bugs_v02 import HX, ORIGIN, with_db


@contextmanager
def statements(db):
    """Collect the SQL statements the session's engine runs."""
    seen = []
    engine = db.bind.sync_engine if hasattr(db.bind, "sync_engine") else db.bind

    def record(conn, cursor, statement, params, context, executemany):
        seen.append(statement)
    event.listen(engine, "before_cursor_execute", record)
    try:
        yield seen
    finally:
        event.remove(engine, "before_cursor_execute", record)


# ---- the latest-balance query, once per service

def test_dashboard_cards_share_one_latest_balance_query(client):  # noqa: F811
    async def run(db):
        service = CalculationService(db)
        with statements(db) as seen:
            balances = await service.get_current_balances()
            await service.get_asset_breakdown()
            await service.get_asset_class_breakdown()
        # The all-accounts query (property equity's per-loan lookup is its own, PERF-1).
        latest = [s for s in seen if "max(balance_snapshots.date)" in s.lower()
                  and s.lstrip().lower().startswith("select accounts.id")]
        # A rollback expires the cached accounts: the next card loads them again.
        await db.rollback()
        again = await service.get_current_balances()
        return (len(latest), [s[:160] for s in latest]), balances, again
    count, before, after = with_db(client, run)
    assert count[0] == 1, count[1]
    assert before["net_worth"] == after["net_worth"]


# ---- PERF-5: bulk categorize is one UPDATE

def test_bulk_categorize_is_one_update_and_locks(client):  # noqa: F811
    ids = [IDS["txn_spend"], IDS["txn_card"]]

    seen = []

    def record(conn, cursor, statement, params, context, executemany):
        if statement.lower().startswith("update transactions"):
            seen.append(statement)

    async def engine_of(db):
        return db.bind.sync_engine if hasattr(db.bind, "sync_engine") else db.bind
    engine = with_db(client, engine_of)
    event.listen(engine, "before_cursor_execute", record)
    try:
        resp = client.post("/transactions/bulk-categorize", headers={**ORIGIN, **HX}, data={
            "transaction_ids": [str(i) for i in ids] + ["not-a-uuid"], "category_id": str(IDS["subcat"])})
    finally:
        event.remove(engine, "before_cursor_execute", record)
    assert resp.status_code == 200 and resp.headers.get("HX-Refresh") == "true"
    assert len(seen) == 1

    async def load(db):
        return (await db.execute(select(Transaction).where(Transaction.id.in_(ids)))).scalars().all()
    for row in with_db(client, load):
        assert (row.category_id, row.category_locked, row.auto_categorized) == (IDS["subcat"], True, False)


# ---- PERF-5: the annual drilldown narrows in SQL, keeping the same rows

def test_annual_drilldown_sql_filter_keeps_exactly_the_same_rows(client, monkeypatch):  # noqa: F811
    metrics = ["spending", "income", "income_less_spending", "net", "contribution",
               "employer_match", "withdrawal"]

    async def run(db):
        service = AnnualReportService(db)
        out = {}
        for year in (TODAY.year, TODAY.year - 1):
            for metric in metrics:
                out[(year, metric)] = await service.get_drilldown(year, metric, today=TODAY)
        return out
    narrowed = with_db(client, run)
    monkeypatch.setattr(AnnualReportService, "_metric_filter", staticmethod(lambda metric: None))
    unfiltered = with_db(client, run)
    for key in narrowed:
        assert narrowed[key]["transactions"] == unfiltered[key]["transactions"], key
        assert {k: v for k, v in narrowed[key].items() if k != "transactions"} == \
            {k: v for k, v in unfiltered[key].items() if k != "transactions"}, key
    assert any(narrowed[key]["transactions"] for key in narrowed)


# ---- PERF-5: Properties page, lifetime sums in SQL

def test_lifetime_totals_match_performance(client):  # noqa: F811
    async def setup(db):
        db.add(RentalExpenseCategory(name="Roof", normalized_name="roof", is_capital_improvement=True))
        await db.flush()
        rows = [("-500.00", IDS["repairs"], "Roof", TODAY - timedelta(days=40)),
                # A refund on the improvement (repairs is a real-estate expense category).
                ("100.00", IDS["repairs"], "Roof", TODAY - timedelta(days=30)),
                # Future, hidden and transfer rows don't count.
                ("-70.00", IDS["repairs"], "Other", TODAY + timedelta(days=5)),
                ("-80.00", IDS["repairs"], "Other", TODAY - timedelta(days=2), {"is_hidden": True}),
                ("-90.00", None, "Roof", TODAY - timedelta(days=2), {"is_transfer": True}),
                # Money in on a non-expense category isn't a refund: no capex effect.
                ("40.00", IDS["rent"], "Roof", TODAY - timedelta(days=3))]
        for n, (amount, cat, rental, when, *extra) in enumerate(rows):
            txn = Transaction(account_id=IDS["checking"], simplefin_id=f"perf5-{n}", date=when,
                              amount=Decimal(amount), description=f"perf5 {n}", category_id=cat,
                              **(extra[0] if extra else {}))
            db.add(txn)
            await db.flush()
            db.add(PropertyTransaction(transaction_id=txn.id, property_id=IDS["property"],
                                       expense_category=rental))
        await db.commit()
    with_db(client, setup)

    async def compare(db):
        loaded = (await db.execute(
            select(PropertyTransaction).where(PropertyTransaction.property_id == IDS["property"])
            .options(selectinload(PropertyTransaction.transaction).selectinload(Transaction.category))
        )).scalars().all()
        python = performance(loaded, Decimal("80000"), Decimal("100000"), today=TODAY)
        sql = (await lifetime_totals(db, {IDS["property"]}, TODAY))[IDS["property"]]
        return python, sql
    python, (net, capex) = with_db(client, compare)
    assert net == python["net"]
    assert capex == python["basis"] - Decimal("80000") == Decimal("400.00")


def test_properties_page_still_renders_performance(client):  # noqa: F811
    page = client.get("/properties/")
    assert page.status_code == 200
    assert "Rental" in page.text
