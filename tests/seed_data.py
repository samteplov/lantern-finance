"""A database with one of everything, shared by the page smoke test and the totals
characterization tests (ROADMAP ENG-2, ENG-3).

`seed(engine, backend, today)` writes rows dated relative to `today`: the smoke
test passes the real date, the characterization test a fixed one so its pinned
totals never drift.

Besides the happy path, the data deliberately includes the cases the open totals
questions are about, so their current behaviour is pinned before anyone changes it:
- C-13: an income category left with the default flags (include_in_spending=True),
  and a contribution category still flagged include_in_spending, with a
  checking-side leg.
- C-12: a Venmo payment that sync's transfer regex would flag (is_transfer=True), and
  a card payment pair that it would not.
- a hidden transaction, a refund, an uncategorized purchase, a disabled account and
  last year's rows.

`make_database(backend, tmp_dir)` builds the schema: SQLite from the models,
Postgres (TEST_DATABASE_URL) in a throwaway schema via the real migration chain.
"""
import asyncio
import os
import uuid
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from pathlib import Path

import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from alembic.script import ScriptDirectory
from sqlalchemy import event, text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

# Fixed ids so tests can name concrete URLs. uuid5, not UUID(int=n): SQLite gives the
# UUID column numeric affinity, so an all-digit hex id would read back as an integer.
IDS = {name: uuid.uuid5(uuid.NAMESPACE_URL, f"smoke/{name}") for name in [
    # accounts
    "checking", "savings", "credit", "brokerage", "tsp", "mortgage", "house_acct", "old_card",
    "ret_savings",
    # categories and rules
    "groceries", "subcat", "rent", "repairs", "salary", "income_default", "contribution",
    "contribution_clean", "match", "withdrawal", "rule",
    # transactions
    "txn_spend", "txn_income", "txn_income_correction", "txn_refund_alone", "txn_income_default", "txn_refund", "txn_p2p", "txn_hidden",
    "txn_cardpay", "txn_cardpay_credit", "txn_uncat",
    "txn_rent", "txn_repair", "txn_contrib", "txn_contrib_ret_savings", "txn_contrib_checking", "txn_contrib_clean", "txn_contrib_reversal", "txn_match", "txn_card", "txn_disabled",
    "txn_withdrawal", "txn_withdrawal_returned", "txn_lastyear_spend", "txn_lastyear_income",
    # everything else
    "holding_stock", "holding_tsp", "property", "receipt", "comparison", "forecast_event",
]}

BALANCES = [
    ("checking", "5200"), ("savings", "15000"), ("credit", "-640"), ("brokerage", "40000"),
    ("tsp", "120000"), ("mortgage", "-310000"), ("house_acct", "450000"), ("old_card", "0"),
    ("ret_savings", "3000"),
]


def month_start(day: date, months_back: int) -> date:
    year, month = day.year, day.month - months_back
    while month < 1:
        year, month = year - 1, month + 12
    return date(year, month, 1)


async def seed(engine, backend: str, today: date) -> None:
    from app.models import (
        Account, AccountType, AppSettings, BalanceSnapshot, Budget, Category, CategoryRule,
        Holding, NetWorthHistory, PlanSettings, Property, PropertyReceipt, PropertyTransaction,
        PropertyValueHistory, RecurringCashFlow, RetirementBalanceHistory, Transaction, TspFundPrice,
    )
    from app.models.property_transaction import RentalExpenseCategory
    from app.routers.military_career import KEY_PREFIX
    from app.services.military_career_inputs import CareerInputs, defaults
    from app.services.rental_reporting import EXPENSE_CATEGORIES

    this_month = month_start(today, 0)
    last_month = month_start(today, 1) + timedelta(days=14)
    two_months_ago = month_start(today, 2) + timedelta(days=9)
    last_december = date(today.year - 1, 12, 10)
    now = datetime.combine(today, time(12))

    async with async_sessionmaker(engine, expire_on_commit=False)() as db:
        if backend == "sqlite":
            # On Postgres, migration 026 seeds these, as it did in production.
            db.add_all(RentalExpenseCategory(name=n, normalized_name=n.casefold(),
                                             is_capital_improvement=n == "Capital improvements")
                       for n in EXPENSE_CATEGORIES)

        def account(key, name, kind, **kw):
            return Account(id=IDS[key], name=name, account_type=kind, institution="Smoke Bank", **kw)

        db.add_all([
            account("checking", "Checking", AccountType.CHECKING),
            account("savings", "Savings", AccountType.SAVINGS),
            account("credit", "Card", AccountType.CREDIT_CARD, is_asset=False,
                    payment_due_day=min(today.day + 10, 28) if today.day < 18 else 5,
                    statement_close_day=1),
            account("brokerage", "Brokerage", AccountType.INVESTMENT, is_liquid=False),
            account("tsp", "TSP", AccountType.INVESTMENT, is_liquid=False, is_retirement=True,
                    contributions_from_paycheck=True),
            account("mortgage", "Mortgage", AccountType.LOAN, is_asset=False, fixed_monthly_payment=1800),
            account("house_acct", "House", AccountType.REAL_ESTATE, is_manual=True, is_liquid=False),
            account("old_card", "Old Card", AccountType.CREDIT_CARD, is_asset=False, is_active=False),
            # A savings account marked retirement: counted as retirement everywhere.
            account("ret_savings", "Retirement Savings", AccountType.SAVINGS, is_retirement=True,
                    contributions_from_paycheck=True),
        ])
        db.add_all([
            Category(id=IDS["groceries"], name="Groceries"),
            Category(id=IDS["subcat"], name="Produce", parent_id=IDS["groceries"]),
            Category(id=IDS["rent"], name="Rent Income", include_in_spending=False,
                     include_in_real_estate_income=True),
            Category(id=IDS["repairs"], name="Rental Repairs", include_in_income=False,
                     include_in_real_estate_expense=True),
            Category(id=IDS["salary"], name="Salary", include_in_spending=False),
            # C-13: the model defaults, as a category created without touching the flags.
            Category(id=IDS["income_default"], name="Side Income"),
            # C-13: a contribution category still counted as spending (the default).
            Category(id=IDS["contribution"], name="TSP Contribution",
                     investment_flow_type=Category.INVESTMENT_FLOW_CONTRIBUTION),
            Category(id=IDS["contribution_clean"], name="Brokerage Contribution", include_in_income=False,
                     include_in_spending=False, investment_flow_type=Category.INVESTMENT_FLOW_CONTRIBUTION),
            Category(id=IDS["match"], name="Employer Match", include_in_income=False, include_in_spending=False,
                     investment_flow_type=Category.INVESTMENT_FLOW_EMPLOYER_MATCH),
            Category(id=IDS["withdrawal"], name="TSP Withdrawal", include_in_income=False,
                     include_in_spending=False, investment_flow_type=Category.INVESTMENT_FLOW_WITHDRAWAL),
        ])
        await db.flush()
        db.add(CategoryRule(id=IDS["rule"], category_id=IDS["groceries"], pattern="market",
                            match_type=CategoryRule.MATCH_CONTAINS))
        db.add(Budget(category_id=IDS["groceries"], monthly_amount=Decimal("600.00")))

        def txn(key, acct, amount, desc, cat, when, **kw):
            return Transaction(id=IDS[key], account_id=IDS[acct], simplefin_id=f"sf-{key}", date=when,
                               amount=Decimal(amount), description=desc,
                               category_id=IDS[cat] if cat else None, **kw)

        db.add_all([
            # this month
            txn("txn_income", "checking", "4200.00", "Payroll", "salary", this_month),
            # C-19: a payroll correction nets against Salary.
            txn("txn_income_correction", "checking", "-200.00", "PAYROLL CORRECTION", "salary", this_month),
            txn("txn_income_default", "checking", "300.00", "Side gig", "income_default", this_month),
            txn("txn_spend", "checking", "-84.12", "Farmers Market", "groceries", today),
            txn("txn_refund", "credit", "20.00", "Market refund", "groceries", today),
            txn("txn_p2p", "checking", "-60.00", "VENMO *DINNER", "groceries", today, is_transfer=True),
            txn("txn_hidden", "checking", "-999.00", "Hidden purchase", "groceries", today, is_hidden=True),
            txn("txn_cardpay", "checking", "-640.00", "CARD AUTOPAY", None, today),
            txn("txn_cardpay_credit", "credit", "640.00", "PAYMENT THANK YOU", None, today),
            txn("txn_uncat", "checking", "-15.50", "Unknown merchant", None, today),
            # last month
            txn("txn_rent", "checking", "2100.00", "Tenant rent", "rent", last_month),
            txn("txn_repair", "checking", "-300.00", "Plumber", "repairs", last_month),
            txn("txn_contrib", "tsp", "500.00", "TSP contribution", "contribution", last_month),
            txn("txn_contrib_ret_savings", "ret_savings", "100.00", "Savings allotment", "contribution_clean",
                last_month),
            # C-13: the checking-side leg of a contribution, in the category that also counts as spending.
            txn("txn_contrib_checking", "checking", "-400.00", "TRANSFER TO TSP", "contribution", last_month),
            txn("txn_contrib_clean", "brokerage", "250.00", "Brokerage deposit", "contribution_clean",
                last_month),
            # C-4: a partial reversal on an investment account nets against the deposit.
            txn("txn_contrib_reversal", "brokerage", "-50.00", "Brokerage deposit reversal",
                "contribution_clean", last_month),
            txn("txn_match", "tsp", "250.00", "Agency match", "match", last_month),
            txn("txn_card", "credit", "-45.00", "Market card purchase", "groceries", last_month),
            txn("txn_disabled", "old_card", "-100.00", "Old card purchase", "groceries", last_month),
            # two months ago and last year
            txn("txn_withdrawal", "tsp", "-100.00", "TSP withdrawal", "withdrawal", two_months_ago),
            # C-4: money put back in a withdrawal category reduces withdrawals.
            txn("txn_withdrawal_returned", "tsp", "20.00", "TSP withdrawal returned", "withdrawal",
                two_months_ago),
            # C-15: a month where Groceries nets positive counts 0, and doesn't
            # offset other months on the Annual Report.
            txn("txn_refund_alone", "credit", "45.00", "Market refund (late)", "groceries", two_months_ago),
            txn("txn_lastyear_spend", "checking", "-200.00", "Market last year", "groceries", last_december),
            txn("txn_lastyear_income", "checking", "4000.00", "Payroll last year", "salary", last_december),
        ])
        for days_ago in (0, 31, 62):
            when = today - timedelta(days=days_ago)
            for key, bal in BALANCES:
                db.add(BalanceSnapshot(account_id=IDS[key], date=when, balance=Decimal(bal)))
            db.add(NetWorthHistory(date=when, total_assets=Decimal("630200"),
                                   total_liabilities=Decimal("310640"), net_worth=Decimal("319560")))
            db.add(RetirementBalanceHistory(date=when, balance=Decimal("120000")))

        db.add_all([
            Holding(id=IDS["holding_stock"], account_id=IDS["brokerage"], ticker="VTI", name="Total Market",
                    shares=Decimal("100"), cost_basis=Decimal("20000"), last_price=Decimal("250"),
                    last_price_updated=now),
            Holding(id=IDS["holding_tsp"], account_id=IDS["tsp"], ticker="C", price_source="tsp",
                    shares=Decimal("1200"), last_price=Decimal("100"), last_price_updated=now),
            TspFundPrice(date=today, fund_code="C", price=Decimal("100.123456")),
        ])
        db.add(Property(id=IDS["property"], name="Rental", address="1 Main St", city="Town", state="VA",
                        zip_code="22000", purchase_date=date(2020, 5, 1), purchase_price=Decimal("380000"),
                        initial_cash_invested=Decimal("80000"), current_value=Decimal("450000"),
                        value_last_updated=now, loan_account_id=IDS["mortgage"],
                        zillow_url="https://www.zillow.com/homedetails/1-Main-St/1_zpid/"))
        db.add(PropertyValueHistory(property_id=IDS["property"], date=today, value=Decimal("450000")))
        await db.flush()
        db.add(PropertyTransaction(transaction_id=IDS["txn_rent"], property_id=IDS["property"]))
        db.add(PropertyTransaction(transaction_id=IDS["txn_repair"], property_id=IDS["property"],
                                   expense_category="Maintenance & repairs"))
        db.add(PropertyReceipt(id=IDS["receipt"], transaction_id=IDS["txn_rent"], filename="lease.pdf",
                               content=b"%PDF-1.4 smoke"))
        db.add(RecurringCashFlow(id=IDS["forecast_event"], account_id=IDS["checking"], name="Paycheck", amount=Decimal("2100.00"),
                                 frequency="biweekly", next_date=today + timedelta(days=3)))
        db.add(PlanSettings())
        career = defaults(today.isoformat(), {})
        career["name"] = "Smoke"
        career["profile"].update(branch="Army", component="Active duty", rank="O-3", age=38, service_years=12,
                                 retirement_system="BRS", filing_status="Single", horizon_age=60)
        for scenario in career["scenarios"]:
            scenario.update(exit_years=1, spending=60000, civilian_spending=60000)
        career["scenarios"][0]["exit_years"] = 10  # 12 + 10 years: eligible to retire
        career["scenarios"][1]["exit_years"] = 0
        db.add(AppSettings(key=KEY_PREFIX + str(IDS["comparison"]),
                           value=CareerInputs.model_validate(career).model_dump_json()))
        await db.commit()


def _run_migration(conn, fn):
    with Operations.context(MigrationContext.configure(conn)):
        fn()


async def _migrate_to_head(engine) -> None:
    scripts = ScriptDirectory(str(Path(__file__).resolve().parents[1] / "alembic"))
    for revision in reversed(list(scripts.walk_revisions(base="base", head="heads"))):
        async with engine.begin() as conn:
            await conn.run_sync(_run_migration, revision.module.upgrade)


async def _create_all(engine) -> None:
    import app.models  # noqa: F401  (registers every table on Base.metadata)
    from app.database import Base

    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)


def make_database(backend: str, tmp_dir: Path):
    """Return (engine, cleanup) for an empty, current-schema database.

    NullPool throughout: callers use the engine from more than one event loop
    (asyncio.run here, TestClient's loop, pytest-asyncio's), so no connection may
    outlive the operation that opened it. Skips the test when backend is
    "postgres" and TEST_DATABASE_URL is unset.
    """
    if backend == "sqlite":
        engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_dir}/seed.db", poolclass=NullPool)

        @event.listens_for(engine.sync_engine, "connect")
        def foreign_keys(conn, _):
            conn.execute("PRAGMA foreign_keys=ON")

        asyncio.run(_create_all(engine))
        return engine, lambda: asyncio.run(engine.dispose())

    url = os.environ.get("TEST_DATABASE_URL")
    if not url:
        pytest.skip("Set TEST_DATABASE_URL to also run on PostgreSQL")
    if not url.startswith("postgresql+asyncpg://"):
        pytest.fail("TEST_DATABASE_URL must use postgresql+asyncpg")
    schema = "seed_test_" + uuid.uuid4().hex
    admin = create_async_engine(url, poolclass=NullPool)

    async def admin_sql(sql):
        async with admin.begin() as conn:
            await conn.execute(text(sql))

    asyncio.run(admin_sql(f'CREATE SCHEMA "{schema}"'))
    engine = create_async_engine(url, poolclass=NullPool,
                                 connect_args={"server_settings": {"search_path": schema}})

    def cleanup():
        asyncio.run(engine.dispose())
        asyncio.run(admin_sql(f'DROP SCHEMA "{schema}" CASCADE'))
        asyncio.run(admin.dispose())

    try:
        asyncio.run(_migrate_to_head(engine))
    except BaseException:
        cleanup()
        raise
    return engine, cleanup
