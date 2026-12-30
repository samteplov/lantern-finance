"""PERF-3 (approved 12-27): "Refresh all prices" and the daily task fetch each
Yahoo ticker once, several at a time, instead of once per holding in sequence."""
import asyncio
from decimal import Decimal as D

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.database import Base
from app.models import Account, AccountType, Holding
from app.services.stock_prices import StockPriceService


@pytest.fixture
async def db(tmp_path):
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path}/prices.db")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    async with async_sessionmaker(engine, expire_on_commit=False)() as session:
        yield session
    await engine.dispose()


async def test_each_ticker_is_fetched_once_and_in_parallel(db, monkeypatch):
    accounts = [Account(name=f"Brokerage {i}", account_type=AccountType.INVESTMENT) for i in range(3)]
    db.add_all(accounts)
    await db.flush()
    for account in accounts:
        db.add(Holding(account_id=account.id, ticker="vti", shares=D(1)))
    db.add(Holding(account_id=accounts[0].id, ticker="BND", shares=D(1)))
    db.add(Holding(account_id=accounts[0].id, ticker="NOPE", shares=D(1)))
    await db.commit()

    calls, running, peak = [], 0, 0

    async def fake_fetch(self, ticker):
        nonlocal running, peak
        calls.append(ticker)
        running += 1
        peak = max(peak, running)
        await asyncio.sleep(0.01)
        running -= 1
        prices = {"VTI": 250.5, "BND": 72.0}
        return {"price": prices[ticker], "name": f"{ticker} fund"} if ticker in prices else None

    monkeypatch.setattr(StockPriceService, "fetch_price", fake_fetch)
    updated = await StockPriceService(db).update_all_holdings()

    assert sorted(calls) == ["BND", "NOPE", "VTI"]  # VTI once, not three times
    assert peak > 1  # fetched concurrently
    assert updated == 4  # three VTI holdings and BND; NOPE has no price
    holdings = (await db.scalars(select(Holding))).all()
    assert {h.ticker.upper(): h.last_price for h in holdings} == {"VTI": D("250.5"), "BND": D("72"), "NOPE": None}
    assert all(h.name == "VTI fund" for h in holdings if h.ticker == "vti")


async def test_concurrency_is_capped(db, monkeypatch):
    account = Account(name="Brokerage", account_type=AccountType.INVESTMENT)
    db.add(account)
    await db.flush()
    for i in range(12):
        db.add(Holding(account_id=account.id, ticker=f"T{i}", shares=D(1)))
    await db.commit()
    running, peak = 0, 0

    async def fake_fetch(self, ticker):
        nonlocal running, peak
        running += 1
        peak = max(peak, running)
        await asyncio.sleep(0.01)
        running -= 1
        return {"price": 1.0}

    monkeypatch.setattr(StockPriceService, "fetch_price", fake_fetch)
    assert await StockPriceService(db).update_all_holdings() == 12
    assert peak <= StockPriceService.MAX_CONCURRENT_FETCHES
