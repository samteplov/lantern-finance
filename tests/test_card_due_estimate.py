"""ROADMAP C-10 (approved 12-27): what the card due estimate counts.

- A card payment pays the previous statement, so it never reduces this one,
  even when it isn't flagged as a transfer.
- A balance transfer is a real charge the statement bills, though sync flags
  it a transfer.
- A refund still reduces it (a $2.55 parking refund, say).
- The drilldown lists exactly the rows the estimate counts.
"""
from datetime import date
from decimal import Decimal as D

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.database import Base
from app.models import Account, AccountType, Category, Transaction
from app.routers.payments import _statement_net_amount, _statement_transactions

START, END = date(2026, 11, 2), date(2026, 12, 1)


@pytest.fixture
async def db(tmp_path):
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path}/due.db")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    async with async_sessionmaker(engine, expire_on_commit=False)() as session:
        yield session
    await engine.dispose()


async def card_with(db, rows):
    card = Account(name="Card", account_type=AccountType.CREDIT_CARD, is_asset=False, statement_close_day=1)
    transfer_cat = Category(name="Transfers", include_in_spending=False)
    db.add_all([card, transfer_cat])
    await db.flush()
    for description, amount, flags in rows:
        db.add(Transaction(account_id=card.id, date=date(2026, 11, 15), amount=D(amount), description=description,
                           is_transfer=flags.get("transfer", False),
                           category_id=transfer_cat.id if flags.get("transfer_cat") else None))
    await db.commit()
    return card


async def test_unflagged_card_payment_does_not_reduce_the_estimate(db):
    card = await card_with(db, [("GROCERY", "-300", {}), ("PAYMENT THANK YOU", "1200", {})])
    assert await _statement_net_amount(db, card, START, END) == D(-300)  # was +900 -> $0 due


async def test_balance_transfer_counts_though_flagged(db):
    card = await card_with(db, [("BALANCE TRANSFER", "-2000", {"transfer": True}),
                                ("BAL XFER FROM CARD 2", "-500", {"transfer": True})])
    assert await _statement_net_amount(db, card, START, END) == D(-2500)


async def test_refund_still_reduces_and_transfers_still_skip(db):
    card = await card_with(db, [
        ("SPOTHERO", "-20", {}),
        ("SPOTHERO REFUND", "2.55", {}),
        ("ONLINE TRANSFER", "-50", {"transfer": True}),
        ("MOVED", "-70", {"transfer_cat": True}),
    ])
    assert await _statement_net_amount(db, card, START, END) == D("-17.45")


async def test_drilldown_rows_match_the_estimate(db):
    card = await card_with(db, [("GROCERY", "-300", {}), ("AUTOPAY PAYMENT", "1200", {}),
                                ("BALANCE TRANSFER", "-100", {"transfer": True})])
    rows = await _statement_transactions(db, card, START, END)
    assert sorted(t.description for t in rows) == ["BALANCE TRANSFER", "GROCERY"]
