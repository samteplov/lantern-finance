"""ROADMAP C-8 (approved 12-27): a holding with no price.

It used to count as $0 on every page, and the daily snapshot saved the lower
number into history. Now an unpriced holding counts at its cost basis; if any
holding has neither, the account keeps its latest balance, and the snapshot
doesn't write a lower one.
"""
import asyncio
from datetime import date, timedelta
from decimal import Decimal as D

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker

from app.models import Account, AccountType, BalanceSnapshot, Holding, NetWorthHistory
from app.services.calculations import CalculationService
from app.services.planning import PlanningService
from tests.seed_data import make_database
from tests.test_page_smoke import client, smoke_app  # noqa: F401 (fixtures)

TODAY = date(2026, 12, 27)


@pytest.fixture(params=["sqlite", "postgres"])
def engine(request, tmp_path):
    eng, cleanup = make_database(request.param, tmp_path)
    yield request.param, eng
    cleanup()


async def setup(engine, *, basis):
    async with async_sessionmaker(engine)() as db:
        account = Account(name="Manual brokerage", account_type=AccountType.INVESTMENT, is_manual=True,
                          institution="Me")
        db.add(account)
        await db.flush()
        account_id = account.id
        db.add(BalanceSnapshot(account_id=account.id, date=TODAY - timedelta(days=1), balance=D("61000")))
        db.add(Holding(account_id=account.id, ticker="VTI", shares=D(100), last_price=D(250)))
        db.add(Holding(account_id=account.id, ticker="FXAIX", shares=D(200), last_price=None,
                       cost_basis=D(basis) if basis else None))
        await db.commit()
        return account_id


def run(coro):
    return asyncio.run(coro)


def test_unpriced_holding_counts_at_cost_basis(engine):
    backend, eng = engine

    async def check():
        await setup(eng, basis="36000")
        async with async_sessionmaker(eng, expire_on_commit=False)() as db:
            calc = CalculationService(db)
            assert (await calc.get_current_balances())["total_assets"] == D(61000)  # was 25,000
            breakdown = await calc.get_asset_breakdown()
            assert breakdown["liquid"]["total"] + breakdown["non_liquid"]["total"] == D(61000)
            assert (await calc.get_asset_class_breakdown())["total"] == D(61000)
            from app.services.investments import InvestmentAnalyticsService
            service = InvestmentAnalyticsService(db)
            stats = service._build_holdings_summary(await service._get_account_holding_rows("all"))
            assert stats[4] == D(61000)  # total_value; Investments page showed 25,000
            start = await PlanningService(db).get_starting_snapshot()
            assert start["taxable"] == D(61000)
            if backend == "postgres":
                await calc.snapshot_daily_account_balances(TODAY)
                saved = await db.scalar(select(BalanceSnapshot.balance).where(BalanceSnapshot.date == TODAY))
                assert saved == D(61000)
    run(check())


def test_no_price_and_no_basis_keeps_the_last_balance(engine):
    backend, eng = engine

    async def check():
        account_id = await setup(eng, basis=None)
        async with async_sessionmaker(eng, expire_on_commit=False)() as db:
            calc = CalculationService(db)
            assert (await calc.get_current_balances())["total_assets"] == D(61000)  # was 25,000
            if backend == "postgres":
                await calc.snapshot_daily_account_balances(TODAY)
                saved = await db.scalar(select(BalanceSnapshot.balance).where(
                    BalanceSnapshot.account_id == account_id, BalanceSnapshot.date == TODAY))
                assert saved == D(61000)  # not 25,000 (or 0 with nothing priced)
                nw = await calc.calculate_and_save_net_worth(TODAY)
                assert nw.total_assets == D(61000)
                assert (await db.scalar(select(NetWorthHistory.total_assets))) == D(61000)
    run(check())


def test_helpers(engine):
    backend, eng = engine
    if backend != "sqlite":
        pytest.skip("pure helpers: once is enough")
    from app.services.holdings_value import holding_value, holdings_total, manual_holdings_values

    async def check():
        account_id = await setup(eng, basis="36000")
        async with async_sessionmaker(eng, expire_on_commit=False)() as db:
            account = await db.get(Account, account_id)
            assert await manual_holdings_values(db, [account]) == {account_id: D(61000)}
            holdings = (await db.scalars(select(Holding).order_by(Holding.ticker))).all()
            assert holdings_total(holdings) == D(61000)
            unpriced = next(h for h in holdings if h.last_price is None)
            unpriced.cost_basis = D(0)  # a $0 basis is unknown, not a $0 value
            assert holding_value(unpriced) is None and holdings_total(holdings) is None
            unpriced.cost_basis = None
            assert holdings_total(holdings) is None
    run(check())


def test_accounts_list_shows_cost_basis_value(client):  # noqa: F811
    """The Accounts page values the seed brokerage's unpriced holding at cost."""
    import asyncio as aio

    from sqlalchemy import update

    from app.database import get_db
    from tests.seed_data import IDS

    async def unprice():
        agen = client.app.dependency_overrides[get_db]()
        db = await agen.__anext__()
        await db.execute(update(Account).where(Account.id == IDS["brokerage"]).values(is_manual=True))
        await db.execute(update(Holding).where(Holding.id == IDS["holding_stock"]).values(last_price=None))
        await db.commit()
        await agen.aclose()

    aio.run(unprice())
    html = client.get("/accounts").text
    assert "20,000.00" in html  # VTI's cost basis; was $0.00
