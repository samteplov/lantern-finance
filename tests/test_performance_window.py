"""ROADMAP C-6 and C-20 (approved 12-27): which deposits count against an
account's performance row.

gain = end balance - start balance - net flows. A snapshot is the balance at
the end of its day, so only flows after the start snapshot's date, through the
end snapshot's date, belong in "net flows". The old window was the period
(period_start..period_end), which subtracted deposits already in the start
balance twice.
"""
from datetime import date, timedelta
from decimal import Decimal as D

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

import app.services.investments as investments_module
from app.database import Base
from app.models import Account, AccountType, BalanceSnapshot, Category, Transaction
from app.services.investments import InvestmentAnalyticsService

TODAY = date(2026, 12, 27)
START_1M = TODAY - timedelta(days=30)  # Nov 27


@pytest.fixture
async def db(tmp_path, monkeypatch):
    monkeypatch.setattr(investments_module, "local_today", lambda: TODAY)
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path}/perf.db")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    async with async_sessionmaker(engine, expire_on_commit=False)() as session:
        yield session
    await engine.dispose()


async def brokerage(db, snapshots, deposits):
    contribution = Category(name="Contribution", include_in_spending=False,
                            investment_flow_type=Category.INVESTMENT_FLOW_CONTRIBUTION)
    account = Account(name="Brokerage", account_type=AccountType.INVESTMENT, institution="Bank")
    db.add_all([contribution, account])
    await db.flush()
    for when, balance in snapshots:
        db.add(BalanceSnapshot(account_id=account.id, date=when, balance=D(balance)))
    for when, amount in deposits:
        db.add(Transaction(account_id=account.id, date=when, amount=D(amount), description="Deposit",
                           category_id=contribution.id))
    await db.commit()
    return account


async def row(db, account, window="1m"):
    summary = {"id": str(account.id), "name": account.name, "institution": "Bank", "is_manual": False}
    rows, _, _ = await InvestmentAnalyticsService(db)._build_account_performance_rows([summary], window)
    return rows[0]


async def test_c6_opening_deposit_is_not_a_loss(db):
    # Opened Dec 1 with a $10,000 deposit; first snapshot that day; unchanged since.
    account = await brokerage(db, [(date(2026, 12, 1), "10000"), (TODAY, "10000")],
                              [(date(2026, 12, 1), "10000")])
    r = await row(db, account)
    assert r["start_inferred"] and r["start_date"] == date(2026, 12, 1)
    assert r["contributions"] == 0
    assert r["gain_loss"] == 0  # was -10,000


async def test_c20_deposit_on_the_start_day_is_in_the_start_balance(db):
    account = await brokerage(db, [(START_1M, "50500"), (TODAY, "51000")], [(START_1M, "500")])
    r = await row(db, account)
    assert r["contributions"] == 0
    assert r["gain_loss"] == D(500)  # was 0


async def test_deposits_in_the_window_still_count(db):
    account = await brokerage(db, [(START_1M, "50000"), (TODAY, "51500")],
                              [(START_1M + timedelta(days=1), "500"), (TODAY, "500")])
    r = await row(db, account)
    assert r["contributions"] == D(1000)
    assert r["gain_loss"] == D(500)


async def test_a_deposit_after_an_older_end_balance_waits(db):
    # The bank's balance lags: the last snapshot is Dec 20, a deposit Dec 24 isn't in it.
    account = await brokerage(db, [(START_1M, "50000"), (date(2026, 12, 20), "50300")],
                              [(date(2026, 12, 24), "1000")])
    r = await row(db, account)
    assert r["contributions"] == 0
    assert r["gain_loss"] == D(300)


async def test_a_gap_before_the_window_counts_the_deposits_since_the_snapshot(db):
    # Last snapshot before the window is Nov 10; a deposit Nov 20 is in the Dec balance, not in Nov 10's.
    account = await brokerage(db, [(date(2026, 11, 10), "40000"), (TODAY, "41500")],
                              [(date(2026, 11, 20), "1000")])
    r = await row(db, account)
    assert r["contributions"] == D(1000)
    assert r["gain_loss"] == D(500)


async def test_drilldown_lists_the_same_window(db):
    account = await brokerage(db, [(date(2026, 12, 1), "10000"), (TODAY, "10600")],
                              [(date(2026, 12, 1), "10000"), (date(2026, 12, 10), "500")])
    r = await row(db, account)
    drill = await InvestmentAnalyticsService(db).get_account_flow_drilldown(str(account.id), "1m", "contribution")
    assert drill["total"] == r["contributions"] == D(500)
    assert [t["date"] for t in drill["transactions"]] == [date(2026, 12, 10)]
    assert drill["period_start"] == date(2026, 12, 2) and drill["period_end"] == TODAY
