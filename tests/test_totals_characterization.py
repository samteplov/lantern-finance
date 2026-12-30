"""Pin the totals the dashboard, reports, annual report and investments pages compute today.

ROADMAP ENG-3. These are characterization tests: the pinned numbers are what the code
does now, not a claim that they are right. Some are known to be wrong and are pinned on
purpose so that fixing them shows up as a reviewed diff (see tests/seed_data.py):
- C-13: "Side Income" (default flags) is missing from income. The "TRANSFER TO TSP"
  leg, in a contribution category still flagged include_in_spending, is NOT counted
  as spending (the roadmap's double-count does not reproduce); it counts once, as a
  brokerage contribution, because it sits in a non-retirement account.
- C-12: the Venmo payment is missing from spending; the card autopay counts as
  uncategorized spending on top of the card purchases.

When a change is meant to move totals, regenerate and review the diff:

    UPDATE_GOLDEN=1 TEST_DATABASE_URL=postgresql+asyncpg://... pytest tests/test_totals_characterization.py

and say in the change which totals moved and why (CLAUDE.md: totals changes need
approval). The golden file is written from the Postgres pass, which runs every
method; the SQLite pass must reproduce every value it can compute.
"""
import asyncio
import datetime as dt
import difflib
import json
import os
from decimal import Decimal
from pathlib import Path

import httpx
import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker

from tests.seed_data import make_database, seed

GOLDEN = Path(__file__).parent / "golden" / "totals.json"
TODAY = dt.date(2026, 6, 15)

# Methods whose queries use Postgres-only SQL (func.date_trunc).
POSTGRES_ONLY = {"reports.monthly_comparison", "dashboard.savings_investments_history", "investments.page_data"}


class FrozenDate(dt.date):
    @classmethod
    def today(cls):
        return TODAY


class FrozenDateTime(dt.datetime):
    @classmethod
    def utcnow(cls):
        return dt.datetime.combine(TODAY, dt.time(12))

    @classmethod
    def now(cls, tz=None):
        return dt.datetime.combine(TODAY, dt.time(12), tzinfo=tz)


@pytest.fixture
def frozen_clock(monkeypatch):
    """The services read date.today() themselves; pin it so the windows never move."""
    import app.services.annual_reports as annual_reports
    import app.services.calculations as calculations
    import app.services.investments as investments
    import app.services.rental_reporting as rental_reporting
    import app.services.stock_prices as stock_prices
    import app.timeutils as timeutils

    import importlib
    import pkgutil

    import app.services.calc as calc

    # Every calc module that imports `date` (ENG-9), found rather than listed,
    # so a new module can't be missed.
    calc_modules = [importlib.import_module(f"app.services.calc.{m.name}") for m in pkgutil.iter_modules(calc.__path__)]
    for module in (annual_reports, investments, rental_reporting, *calc_modules):
        if hasattr(module, "date"):
            monkeypatch.setattr(module, "date", FrozenDate)
    assert not hasattr(calculations, "date")  # the facade has no code of its own
    # local_today() (C-9) reads datetime from app.timeutils, frozen below.
    # utcnow() reads datetime from app.timeutils, so this freezes it everywhere.
    for module in (timeutils, stock_prices):
        monkeypatch.setattr(module, "datetime", FrozenDateTime)


@pytest.fixture(scope="module", params=["sqlite", "postgres"])
def seeded(request, tmp_path_factory):
    backend = request.param
    engine, cleanup = make_database(backend, tmp_path_factory.mktemp("totals"))
    try:
        asyncio.run(seed(engine, backend, TODAY))
        yield backend, engine
    finally:
        cleanup()


def normalize(value):
    """JSON-comparable, and identical on SQLite and Postgres.

    Decimals are fixed to 4 places, and lists of id-keyed records are sorted by id
    (see below). Decimals: SQLite returns sums as floats with binary
    noise and Postgres keeps the column scale, so "770200.0000" and "770200.00"
    must compare equal. Sub-cent differences are not what these tests watch.
    """
    if isinstance(value, Decimal):
        return str(value.quantize(Decimal("0.0001")))
    if isinstance(value, float):
        return str(Decimal(repr(value)).quantize(Decimal("0.0001")))
    if isinstance(value, (dt.date, dt.datetime)):
        return value.isoformat()
    if isinstance(value, dict):
        return {str(k): normalize(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        items = [normalize(v) for v in value]
        # Lists of records (accounts, categories) carry ids; some queries have no
        # ORDER BY, so SQLite and Postgres return them in different orders. Display
        # order is not what these tests pin. Series (months, sparklines) have no ids
        # and keep their order.
        if items and all(isinstance(i, dict) and "id" in i for i in items):
            items.sort(key=lambda i: str(i["id"]))
        return items
    if value is None or isinstance(value, (bool, int, str)):
        return value
    if hasattr(value, "value") and type(value).__module__.startswith("app."):  # enums
        return value.value
    return f"<{type(value).__name__}>"


def as_numbers(value):
    if isinstance(value, bool):
        return value
    if isinstance(value, int):
        return normalize(Decimal(value))
    if isinstance(value, dict):
        return {k: as_numbers(v) for k, v in value.items()}
    if isinstance(value, list):
        return [as_numbers(v) for v in value]
    return value


async def compute(engine, backend) -> dict:
    from app.services.annual_reports import AnnualReportService
    from app.services.calculations import CalculationService
    from app.services.investments import InvestmentAnalyticsService

    this_year, this_month = TODAY.year, TODAY.month
    last_month = 5
    async with async_sessionmaker(engine, expire_on_commit=False)() as db:
        calc = CalculationService(db)
        calls = {
            "dashboard.current_balances": lambda: calc.get_current_balances(),
            "dashboard.asset_breakdown": lambda: calc.get_asset_breakdown(),
            "dashboard.asset_class_breakdown": lambda: calc.get_asset_class_breakdown(),
            "dashboard.property_equity": lambda: calc.get_property_equity_totals(),
            "dashboard.budget": lambda: calc.get_budget_snapshot(this_year, this_month),
            "dashboard.balance_change_30d": lambda: calc.get_balance_change_snapshot(30),
            "dashboard.net_worth_history_90d": lambda: calc.get_net_worth_history(days=90),
            "dashboard.savings_investments_history": lambda: calc.get_savings_investments_history(months=6),
            "reports.monthly_spending.this_month": lambda: calc.get_monthly_spending(this_year, this_month,
                                                                                  respect_show_transactions=True),
            "reports.monthly_spending.last_month": lambda: calc.get_monthly_spending(this_year, last_month,
                                                                                  respect_show_transactions=True),
            "reports.income_sources.this_month": lambda: calc.get_monthly_income_sources(this_year, this_month),
            "reports.contribution_breakdown.last_month":
                lambda: calc.get_monthly_contribution_breakdown(this_year, last_month),
            "reports.savings_investments.last_month":
                lambda: calc.get_savings_investments_by_type(this_year, last_month),
            "reports.monthly_comparison": lambda: calc.get_monthly_comparison(12),
            "annual.this_year": lambda: AnnualReportService(db).get_report(this_year, TODAY),
            "annual.last_year": lambda: AnnualReportService(db).get_report(this_year - 1, TODAY),
            "investments.page_data": lambda: InvestmentAnalyticsService(db).get_page_data(),
        }
        results = {}
        for name, call in calls.items():
            if backend == "sqlite" and name in POSTGRES_ONLY:
                continue
            results[name] = normalize(await call())
            await db.rollback()  # each call starts clean, as each page request does
        return results


@pytest.fixture
def no_network(monkeypatch):
    """Prices must come from the seeded rows, never from Yahoo or tsp.gov."""
    import yfinance

    def blocked(*args, **kwargs):
        raise httpx.ConnectError("network disabled in characterization tests")

    monkeypatch.setattr(httpx.AsyncClient, "send", blocked)
    monkeypatch.setattr(yfinance, "Ticker", blocked)


async def test_totals_match_golden(seeded, frozen_clock, no_network):
    backend, engine = seeded
    actual = await compute(engine, backend)

    if os.environ.get("UPDATE_GOLDEN") and backend == "postgres":
        GOLDEN.parent.mkdir(exist_ok=True)
        GOLDEN.write_text(json.dumps(actual, indent=1, sort_keys=True) + "\n")
        pytest.skip(f"wrote {GOLDEN.name}; review the diff before committing")

    expected = json.loads(GOLDEN.read_text())
    if backend == "postgres":
        assert sorted(actual) == sorted(expected), "methods added or removed: regenerate the golden file"
    if backend == "sqlite":
        # SQLite's SUM returns an int when every summed value is whole, where
        # Postgres returns a Decimal; compare those numbers by value.
        actual, expected = as_numbers(actual), as_numbers(expected)
    changed = [name for name, value in actual.items() if value != expected[name]]
    if changed:
        diff = "".join(
            line
            for name in changed
            for line in difflib.unified_diff(
                json.dumps(expected[name], indent=1, sort_keys=True).splitlines(keepends=True),
                json.dumps(actual[name], indent=1, sort_keys=True).splitlines(keepends=True),
                fromfile=f"golden {name}", tofile=f"{backend} {name}",
            )
        )
        pytest.fail(f"totals changed on {backend}: {changed}. If intended, regenerate with UPDATE_GOLDEN=1 "
                    f"(see module docstring) and review the diff.\n{diff}", pytrace=False)


def test_golden_pins_the_known_open_questions():
    """Readable anchors for the numbers C-12 and C-13 will change, so the decision is visible."""
    golden = json.loads(GOLDEN.read_text())
    june = golden["reports.monthly_spending.this_month"]
    # C-13: Payroll 4200 counts; "Side Income" 300 (default flags) does not.
    # C-19: the 200 payroll correction nets against Salary.
    assert june["total_income"] == "4000.0000"
    # C-12: Groceries = 84.12 purchase - 20 refund; the 60 Venmo payment is excluded as a
    # transfer, and the 640 card autopay sits in Uncategorized (640 + 15.50).
    by_name = {c["name"]: c["amount"] for c in june["categories"]}
    assert by_name["Groceries"] == "64.1200"
    assert by_name["Uncategorized"] == "655.5000"

    may = golden["reports.monthly_spending.last_month"]
    # C-13: spending is 300 repairs + 45 groceries; the 400 "TRANSFER TO TSP" is not in it.
    assert may["total_spending"] == "345.0000"
    # ...it is a brokerage contribution instead (250 deposit - 50 reversal (C-4) + 400), and
    # Net subtracts it once: 2100 rent - 345 spending - 600 non-retirement contributions.
    assert golden["reports.contribution_breakdown.last_month"]["brokerage"] == "600.0000"
    assert may["net"] == "1155.0000"
