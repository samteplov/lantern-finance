"""ROADMAP C-11 (approved 12-27).

- One property-equity rule (value - owned loan, even with no value entered) on
  the dashboard, Properties, /plan and the military calculator.
- A synced card or loan with a positive balance (overpaid) is a credit, not
  debt: abs() counted it as owed, so net worth was low by twice the credit.
- PERF-1: property equity is computed once per CalculationService.
"""
import asyncio
import re
from datetime import date
from decimal import Decimal as D

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker

from app.models import Account, AccountType, BalanceSnapshot, Property
from app.services.calculations import CalculationService, owed_and_credit
from app.services.planning import PlanningService
from tests.seed_data import make_database
from tests.test_page_smoke import client, smoke_app  # noqa: F401 (fixtures)

TODAY = date(2026, 12, 27)


def test_owed_and_credit():
    synced = Account(name="Card", account_type=AccountType.CREDIT_CARD, is_asset=False, is_manual=False)
    manual = Account(name="Student loan", account_type=AccountType.LOAN, is_asset=False, is_manual=True)
    assert owed_and_credit(synced, D("-500")) == (D(500), 0)
    assert owed_and_credit(synced, D("120")) == (0, D(120))
    assert owed_and_credit(synced, None) == (0, 0)
    assert owed_and_credit(manual, D("99843")) == (D(99843), 0)  # entered positive, still owed


@pytest.fixture(params=["sqlite", "postgres"])
def engine(request, tmp_path):
    eng, cleanup = make_database(request.param, tmp_path)
    yield request.param, eng
    cleanup()


def test_overpaid_card_counts_as_an_asset_everywhere(engine):
    backend, eng = engine

    async def check():
        async with async_sessionmaker(eng, expire_on_commit=False)() as db:
            checking = Account(name="Checking", account_type=AccountType.CHECKING, institution="B")
            card = Account(name="Card", account_type=AccountType.CREDIT_CARD, is_asset=False, institution="B")
            owing = Account(name="Other card", account_type=AccountType.CREDIT_CARD, is_asset=False,
                            institution="B")
            db.add_all([checking, card, owing])
            await db.flush()
            for account, balance in ((checking, "1000"), (card, "150"), (owing, "-400")):
                db.add(BalanceSnapshot(account_id=account.id, date=TODAY, balance=D(balance)))
            await db.commit()
            calc = CalculationService(db)
            balances = await calc.get_current_balances()
            assert balances["total_assets"] == D(1150)
            assert balances["total_liabilities"] == D(400)  # was 550
            # The pies add up to Total Assets; the credit is cash.
            breakdown = await calc.get_asset_breakdown()
            assert breakdown["liquid"]["total"] + breakdown["non_liquid"]["total"] == D(1150)
            classes = await calc.get_asset_class_breakdown()
            assert classes["total"] == D(1150)
            cash = next(c for c in classes["breakdown"] if c["class"] == "cash")
            assert {"name": "Card", "balance": D(150)}.items() <= next(
                a for a in cash["accounts"] if a["name"] == "Card").items()
            listed = {a["name"]: a["counts_as_asset"] for a in balances["accounts"]}
            assert listed == {"Checking": True, "Card": True, "Other card": False}
            start = await PlanningService(db).get_starting_snapshot()
            assert start["cash"] == D(1150) and start["liabilities"] == D(400)
            if backend == "postgres":
                nw = await calc.calculate_and_save_net_worth(TODAY)
                assert (nw.total_assets, nw.total_liabilities, nw.net_worth) == (D(1150), D(400), D(750))
    asyncio.run(check())


def test_unvalued_property_loan_counts_on_every_page(engine):
    backend, eng = engine

    async def check():
        async with async_sessionmaker(eng, expire_on_commit=False)() as db:
            loan = Account(name="Lot loan", account_type=AccountType.LOAN, is_asset=False, institution="B")
            db.add(loan)
            await db.flush()
            db.add(BalanceSnapshot(account_id=loan.id, date=TODAY, balance=D("-100000")))
            db.add(Property(name="Lot", address="2 Main", city="X", state="VA", zip_code="1",
                            current_value=None, loan_account_id=loan.id))
            await db.commit()
            dashboard = (await CalculationService(db).get_current_balances())["net_worth"]
            plan = await PlanningService(db).get_starting_snapshot()
            assert dashboard == D(-100000)
            assert plan["net_worth"] == dashboard  # /plan dropped the loan
    asyncio.run(check())


def test_properties_page_total_equity_counts_the_loan(client, monkeypatch):  # noqa: F811
    from app.services.property_valuation import PropertyValuationService

    real = PropertyValuationService.get_all_properties_with_equity

    async def unvalued(self, *args, **kwargs):
        rows = await real(self, *args, **kwargs)
        for row in rows:
            row.update(equity=None, adjusted_value=None, loan_balance=D("50000"))
        return rows

    monkeypatch.setattr(PropertyValuationService, "get_all_properties_with_equity", unvalued)
    html = client.get("/properties").text
    total = re.search(r"Total Equity.*?stat-value[^>]*>([^<]+)<", html, re.S).group(1).strip()
    assert total == f"-${50000 * len(re.findall('No value entered: counts the loan', html)):,}"
    assert "No value entered: counts the loan" in html


def test_property_equity_is_computed_once_per_service(monkeypatch):
    from app.services import property_valuation

    count = []

    async def fake(self):
        count.append(1)
        return []

    monkeypatch.setattr(property_valuation.PropertyValuationService, "get_all_properties_with_equity", fake)

    async def check():
        calc = CalculationService(db=None)
        first = await calc.get_property_equity_totals()
        assert await calc.get_property_equity_totals() is first
    asyncio.run(check())
    assert count == [1]


def test_concurrent_net_worth_insert_keeps_the_newer_numbers(engine, monkeypatch):
    """Two jobs computing today's row at once: the loser of the insert race
    updates the row instead of failing with an IntegrityError."""
    from sqlalchemy import select

    from app.models import NetWorthHistory

    backend, eng = engine
    if backend != "postgres":
        pytest.skip("needs the Postgres unique constraint")

    async def check():
        async with async_sessionmaker(eng, expire_on_commit=False)() as db:
            checking = Account(name="Checking", account_type=AccountType.CHECKING, institution="B")
            db.add(checking)
            await db.flush()
            db.add(BalanceSnapshot(account_id=checking.id, date=TODAY, balance=D("1000")))
            await db.commit()
            calc = CalculationService(db)
            real_execute = db.execute
            raced = []

            async def execute(statement, *args, **kwargs):
                result = await real_execute(statement, *args, **kwargs)
                text = str(statement)
                if not raced and "FROM net_worth_history" in text and "net_worth_history.date =" in text:
                    raced.append(1)
                    async with async_sessionmaker(eng)() as other:  # the other job wins the insert
                        other.add(NetWorthHistory(date=TODAY, total_assets=D(1), total_liabilities=D(0),
                                                  net_worth=D(1)))
                        await other.commit()
                return result

            monkeypatch.setattr(db, "execute", execute)
            nw = await calc.calculate_and_save_net_worth(TODAY)
            assert raced and nw.net_worth == D(1000)
            monkeypatch.undo()
            rows = (await db.scalars(select(NetWorthHistory))).all()
            assert [(r.date, r.net_worth) for r in rows] == [(TODAY, D(1000))]
    asyncio.run(check())
