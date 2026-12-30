"""ROADMAP C-16 (approved 12-27): the forecast starts from when the balance was read.

A synced balance includes everything up to its last sync. Events due between
that day and today haven't reached it yet (they land today); events due on or
before that day already have (not counted again). Before, events before today
were skipped and today's were always added, so a missed sync left the line
short by the skipped paycheck, and rent that posted this morning was subtracted
twice.
"""
import datetime as dt
from types import SimpleNamespace
from datetime import date
from decimal import Decimal as D

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

import app.services.forecast as forecast_module
from app.database import Base
from app.models import Account, AccountType, BalanceSnapshot, RecurringCashFlow
from app.services.forecast import ForecastService
from app.timeutils import set_app_timezone

TODAY = date(2026, 12, 27)


@pytest.fixture
async def db(tmp_path, monkeypatch):
    monkeypatch.setattr(forecast_module, "local_today", lambda: TODAY)
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path}/forecast.db")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    async with async_sessionmaker(engine, expire_on_commit=False)() as session:
        yield session
    await engine.dispose()


async def checking(db, balance="5000", synced=None, manual=False, error=None, balance_date=None):
    account = Account(name="Checking", account_type=AccountType.CHECKING, is_manual=manual,
                      last_synced_at=synced, last_sync_error=error, last_balance_date=balance_date)
    db.add(account)
    await db.flush()
    db.add(BalanceSnapshot(account_id=account.id, date=TODAY, balance=D(balance)))
    return account


def event(account, name, amount, when, frequency="monthly"):
    return RecurringCashFlow(account_id=account.id, name=name, amount=D(amount), frequency=frequency,
                             next_date=when)


async def test_events_since_a_missed_sync_land_today(db):
    acct = await checking(db, synced=dt.datetime(2026, 12, 24, 15))
    db.add(event(acct, "Paycheck", "3000", date(2026, 11, 26)))
    await db.commit()
    result = await ForecastService(db).get_forecast(days=30)
    assert result["starting_balance"] == D(5000)
    assert result["points"][0]["balance"] == D(8000)  # Dec 26 pay, not in the Dec 24 balance
    assert result["points"][0]["events"][0]["date"] == date(2026, 12, 26)
    assert result["balance_as_of"] == date(2026, 12, 24)
    assert result["stale_accounts"] == ["Checking"]
    assert result["ending_balance"] == D(11000)  # + Jan 26


async def test_todays_event_is_not_counted_again_after_todays_sync(db):
    acct = await checking(db, balance="3000", synced=dt.datetime(2026, 12, 27, 11))
    db.add(event(acct, "Rent", "-2000", TODAY))
    await db.commit()
    result = await ForecastService(db).get_forecast(days=10)
    assert result["points"][0]["balance"] == D(3000)  # was 1,000
    assert result["stale_accounts"] == []


async def test_a_stale_bank_balance_counts_from_its_own_date(db):
    # Synced today, but the bank's balance is from Dec 23 (broken connection).
    acct = await checking(db, synced=dt.datetime(2026, 12, 27, 11), balance_date=date(2026, 12, 23))
    db.add(event(acct, "Paycheck", "3000", date(2026, 11, 26)))
    await db.commit()
    result = await ForecastService(db).get_forecast(days=5)
    assert result["balance_as_of"] == date(2026, 12, 23)
    assert result["stale_accounts"] == ["Checking"]
    assert result["points"][0]["balance"] == D(8000)


async def test_a_one_time_event_since_the_sync_lands_today(db):
    acct = await checking(db, synced=dt.datetime(2026, 12, 25, 11))
    db.add(event(acct, "Refund", "40", date(2026, 12, 26), frequency="once"))
    await db.commit()
    result = await ForecastService(db).get_forecast(days=5)
    assert result["points"][0]["balance"] == D(5040)
    assert result["past_one_time_events"] == []


async def test_todays_events_after_todays_sync_are_listed(db):
    acct = await checking(db, synced=dt.datetime(2026, 12, 27, 11))
    db.add(event(acct, "Rent", "-2000", date(2026, 11, 27)))
    db.add(event(acct, "Fee", "-5", TODAY, frequency="once"))
    await db.commit()
    result = await ForecastService(db).get_forecast(days=5)
    assert sorted(e.name for e in result["already_in_balance_events"]) == ["Fee", "Rent"]
    assert result["past_one_time_events"] == []
    assert result["points"][0]["balance"] == D(5000)


async def test_todays_event_counts_when_not_synced_today(db):
    acct = await checking(db, balance="3000", synced=dt.datetime(2026, 12, 26, 11))
    db.add(event(acct, "Rent", "-2000", TODAY))
    await db.commit()
    result = await ForecastService(db).get_forecast(days=10)
    assert result["points"][0]["balance"] == D(1000)


async def test_manual_accounts_count_todays_events_as_before(db):
    acct = await checking(db, balance="1000", manual=True)
    db.add(event(acct, "Rent", "-500", TODAY))
    db.add(event(acct, "Old bill", "-50", date(2026, 12, 20)))
    await db.commit()
    result = await ForecastService(db).get_forecast(days=10)
    assert result["points"][0]["balance"] == D(500)  # today's rent counts; the old bill doesn't
    assert result["balance_as_of"] == TODAY
    assert result["already_in_balance_events"] == [] and result["stale_accounts"] == []


async def test_past_one_time_events_are_listed_not_counted(db):
    acct = await checking(db, synced=dt.datetime(2026, 12, 27, 11))
    db.add(event(acct, "Tax refund", "900", date(2026, 12, 10), frequency="once"))
    db.add(event(acct, "Insurance", "-300", date(2027, 1, 5), frequency="once"))
    await db.commit()
    result = await ForecastService(db).get_forecast(days=30)
    assert [e.name for e in result["past_one_time_events"]] == ["Tax refund"]
    assert result["ending_balance"] == D(4700)


async def test_a_failed_sync_is_flagged(db):
    await checking(db, synced=dt.datetime(2026, 12, 27, 11), error="Bank login expired")
    await db.commit()
    result = await ForecastService(db).get_forecast(days=5)
    assert result["stale_accounts"] == ["Checking"]


async def test_sync_date_uses_the_household_time_zone(db):
    # 01:00 UTC on Dec 27 is the evening of Dec 26 in New York.
    acct = await checking(db, synced=dt.datetime(2026, 12, 27, 1))
    db.add(event(acct, "Paycheck", "3000", TODAY))
    await db.commit()
    set_app_timezone("America/New_York")
    result = await ForecastService(db).get_forecast(days=5)
    assert result["balance_as_of"] == date(2026, 12, 26)
    assert result["points"][0]["balance"] == D(8000)


async def test_forecast_page_renders_the_notices(db):
    from app.routers.forecast import templates

    acct = await checking(db, synced=dt.datetime(2026, 12, 20, 11))
    db.add(event(acct, "Gift", "100", date(2026, 12, 1), frequency="once"))
    await db.commit()
    result = await ForecastService(db).get_forecast(days=5)
    html = templates.get_template("forecast/index.html").render(
        request=SimpleNamespace(url=SimpleNamespace(path="/forecast"), query_params={}, session={}),
        forecast=result, accounts=[], events=[], frequencies=forecast_module.FREQUENCIES,
        selected_account_id="", candidates=[])
    assert "Balances as of 2026-12-20" in html
    assert "may be out of date for Checking" in html
    assert "Gift (2026-12-01)" in html
