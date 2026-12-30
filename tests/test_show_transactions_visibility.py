"""The dashboard leaves out accounts with "Show Txns" off (ROADMAP C-1).

Its Income, Spending, Net and category chart counted every active account,
while Reports, the Budgets page and the dashboard's own Budget widget left out
accounts with show_transactions = False, so the same month showed different
spending on the same page. Savings and investment contributions still count
every account, as before.
"""
from datetime import date
from decimal import Decimal

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.database import Base
from app.models import Account, AccountType, Budget, Category, Transaction
from app.services.calculations import CalculationService
from tests.test_page_smoke import client, smoke_app  # noqa: F401

TODAY = date.today()


@pytest.fixture
async def db(tmp_path):
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path}/visibility.db")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    async with async_sessionmaker(engine, expire_on_commit=False)() as session:
        shown = Account(name="Everyday Checking", account_type=AccountType.CHECKING, is_active=True)
        hidden = Account(name="Business Card", account_type=AccountType.CREDIT_CARD, is_asset=False,
                         is_active=True, show_transactions=False)
        groceries = Category(name="Groceries")
        salary = Category(name="Salary", include_in_income=True, include_in_spending=False)
        session.add_all([shown, hidden, groceries, salary])
        await session.flush()
        session.add(Budget(category_id=groceries.id, monthly_amount=Decimal("500.00")))

        def txn(account, amount, description, category):
            return Transaction(account_id=account.id, date=TODAY, amount=Decimal(amount),
                               description=description, category_id=category.id)

        session.add_all([
            txn(shown, "-100.00", "Corner Market", groceries),
            txn(hidden, "-40.00", "Client lunch", groceries),
            txn(shown, "3000.00", "Payroll", salary),
            txn(hidden, "250.00", "Client payment", salary),
        ])
        await session.commit()
        yield session
    await engine.dispose()


async def test_dashboard_spending_matches_the_budget_widget(db):
    calc = CalculationService(db)
    monthly = await calc.get_monthly_spending(TODAY.year, TODAY.month, respect_show_transactions=True)
    budget = await calc.get_budget_snapshot(TODAY.year, TODAY.month)
    assert monthly["total_spending"] == Decimal("100.00")
    assert monthly["total_income"] == Decimal("3000.00")
    assert budget["total_actual"] == monthly["total_spending"]
    assert [(c["name"], c["amount"]) for c in monthly["categories"]] == [("Groceries", Decimal("100.00"))]


async def test_the_old_numbers_counted_hidden_accounts(db):
    """What the dashboard showed before: the hidden card's $40 and $250 included."""
    calc = CalculationService(db)
    old = await calc.get_monthly_spending(TODAY.year, TODAY.month)
    assert old["total_spending"] == Decimal("140.00")
    assert old["total_income"] == Decimal("3250.00")


async def test_drilldown_lists_what_the_cards_count(db):
    calc = CalculationService(db)
    for metric, expected in (("spending", ["Corner Market"]), ("income", ["Payroll"])):
        drilldown = await calc.get_monthly_metric_transactions(TODAY.year, TODAY.month, metric,
                                                               respect_show_transactions=True)
        descriptions = [t["description"] if isinstance(t, dict) else t.description
                        for t in drilldown["transactions"]]
        assert descriptions == expected, metric


async def test_savings_and_contributions_ignore_the_setting(db):
    calc = CalculationService(db)
    shown = await calc.get_monthly_spending(TODAY.year, TODAY.month, respect_show_transactions=True)
    everything = await calc.get_monthly_spending(TODAY.year, TODAY.month)
    for key in ("total_savings_investments", "non_retirement_contributions"):
        assert shown[key] == everything[key], key


# ---------------------------------------------------------------- the real dashboard routes

def test_dashboard_routes_ask_for_visible_accounts_only(client, monkeypatch):  # noqa: F811
    if client.backend == "sqlite":
        pytest.skip("the dashboard uses Postgres-only SQL; runs in the Postgres pass")
    calls = []
    real_spending = CalculationService.get_monthly_spending
    real_drilldown = CalculationService.get_monthly_metric_transactions

    async def spending(self, year, month, respect_show_transactions=False):
        calls.append(("spending", respect_show_transactions))
        return await real_spending(self, year, month, respect_show_transactions=respect_show_transactions)

    async def drilldown(self, year, month, metric, respect_show_transactions=False):
        calls.append(("drilldown", respect_show_transactions))
        return await real_drilldown(self, year, month, metric, respect_show_transactions=respect_show_transactions)

    monkeypatch.setattr(CalculationService, "get_monthly_spending", spending)
    monkeypatch.setattr(CalculationService, "get_monthly_metric_transactions", drilldown)
    assert client.get("/").status_code == 200
    assert client.get("/partials/monthly-drilldown?metric=spending").status_code == 200
    assert calls == [("spending", True), ("drilldown", True)]
