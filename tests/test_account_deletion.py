import uuid
from datetime import date, datetime
from decimal import Decimal
from unittest.mock import AsyncMock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import event, func, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.database import Base, get_db
from app.models import (
    Account,
    AccountType,
    BalanceSnapshot,
    DeletedSimpleFINAccount,
    Holding,
    Property,
    PropertyReceipt,
    PropertyTransaction,
    RecurringCashFlow,
    Transaction,
)
from app.models.property_transaction import RentalExpenseCategory
from app.routers.accounts import router as accounts_router
from app.routers.reports import router as reports_router
from app.services.account_deletion import (
    AccountDeletionError,
    assess_account_deletion,
    delete_account,
)
from app.services.simplefin import SimpleFINAccount, SimpleFINTransaction
from app.services.sync import SyncService


@pytest.fixture
async def sessions(tmp_path):
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path}/delete.db")

    @event.listens_for(engine.sync_engine, "connect")
    def foreign_keys(conn, _):
        conn.execute("PRAGMA foreign_keys=ON")

    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    yield async_sessionmaker(engine, expire_on_commit=False)
    await engine.dispose()


async def make_account(db, **overrides):
    values = dict(
        name="Old Checking",
        institution="Test Bank",
        account_type=AccountType.CHECKING,
        is_active=False,
        is_manual=True,
    )
    values.update(overrides)
    account = Account(**values)
    db.add(account)
    await db.flush()
    db.add_all([
        Transaction(account_id=account.id, simplefin_id="t1", date=date(2024, 1, 5),
                    amount=Decimal("-10.00"), description="Coffee"),
        Transaction(account_id=account.id, simplefin_id="t2", date=date(2025, 3, 9),
                    amount=Decimal("-20.00"), description="Groceries", is_hidden=True),
        BalanceSnapshot(account_id=account.id, date=date(2025, 3, 9), balance=Decimal("100")),
        Holding(account_id=account.id, ticker="VTI", shares=Decimal("1")),
        RecurringCashFlow(account_id=account.id, name="Paycheck", amount=Decimal("100"),
                          frequency="monthly", next_date=date(2026, 12, 1)),
    ])
    await db.commit()
    return account


async def count(db, model, **where):
    stmt = select(func.count()).select_from(model)
    for key, value in where.items():
        stmt = stmt.where(getattr(model, key) == value)
    return await db.scalar(stmt)


def client_for(sessions):
    app = FastAPI()
    app.include_router(accounts_router)
    app.include_router(reports_router)

    async def override():
        async with sessions() as db:
            yield db

    app.dependency_overrides[get_db] = override
    return TestClient(app)


async def test_preview_counts_everything_that_will_be_deleted(sessions):
    async with sessions() as db:
        account = await make_account(db, simplefin_id="sf-1")
        impact = await assess_account_deletion(db, account)

    assert impact.can_delete
    assert impact.transaction_count == 2
    assert impact.first_transaction_date == date(2024, 1, 5)
    assert impact.last_transaction_date == date(2025, 3, 9)
    assert impact.hidden_count == 1
    assert impact.balance_snapshot_count == 1
    assert impact.holding_count == 1
    assert impact.recurring_cash_flow_count == 1
    assert impact.creates_tombstone


async def test_delete_removes_account_and_children_and_keeps_others(sessions):
    async with sessions() as db:
        doomed = await make_account(db, simplefin_id="sf-1")
        keeper = await make_account(db, name="Keep Me", simplefin_id="sf-2")

        await delete_account(db, doomed.id, " Old Checking ")

        assert await db.get(Account, doomed.id) is None
        for model in (Transaction, BalanceSnapshot, Holding, RecurringCashFlow):
            assert await count(db, model, account_id=doomed.id) == 0
            assert await count(db, model, account_id=keeper.id) >= 1
        tombstone = await db.scalar(select(DeletedSimpleFINAccount))
        assert tombstone.simplefin_id == "sf-1"
        assert tombstone.account_name == "Old Checking"


@pytest.mark.parametrize(
    "overrides, message",
    [
        (dict(is_active=True), "still enabled"),
        (dict(simplefin_id="sf-1", is_manual=False), "still synced"),
    ],
)
async def test_blocked_accounts_are_not_changed(sessions, overrides, message):
    async with sessions() as db:
        account = await make_account(db, **overrides)
        account_id, account_name = account.id, account.name  # rollback expires ORM objects
        impact = await assess_account_deletion(db, account)
        assert any(message in b for b in impact.blockers)

        with pytest.raises(AccountDeletionError):
            await delete_account(db, account_id, account_name)

        assert await db.get(Account, account_id) is not None
        assert await count(db, Transaction, account_id=account_id) == 2
        assert await count(db, DeletedSimpleFINAccount) == 0


async def test_property_loan_link_blocks_delete(sessions):
    async with sessions() as db:
        account = await make_account(db, account_type=AccountType.LOAN)
        account_id, account_name = account.id, account.name  # rollback expires ORM objects
        db.add(Property(name="Duplex", address="1 Main", city="Town", state="NY",
                        zip_code="10000", loan_account_id=account.id))
        await db.commit()

        impact = await assess_account_deletion(db, account)
        assert impact.loan_for_properties == ["Duplex"]
        with pytest.raises(AccountDeletionError):
            await delete_account(db, account_id, account_name)
        assert await db.get(Account, account_id) is not None


async def test_rental_links_and_receipts_block_delete(sessions):
    async with sessions() as db:
        account = await make_account(db)
        account_id, account_name = account.id, account.name  # rollback expires ORM objects
        db.add(RentalExpenseCategory(name="Other", normalized_name="other"))
        prop = Property(name="Duplex", address="1 Main", city="Town", state="NY", zip_code="10000")
        db.add(prop)
        await db.flush()
        txn_id = await db.scalar(select(Transaction.id).where(Transaction.account_id == account.id).limit(1))
        db.add(PropertyTransaction(transaction_id=txn_id, property_id=prop.id))
        await db.flush()
        db.add(PropertyReceipt(transaction_id=txn_id, filename="r.pdf", content=b"%PDF"))
        await db.commit()

        impact = await assess_account_deletion(db, account)
        assert (impact.rental_link_count, impact.receipt_count) == (1, 1)
        with pytest.raises(AccountDeletionError):
            await delete_account(db, account_id, account_name)
        assert await count(db, PropertyReceipt) == 1
        assert await count(db, Transaction, account_id=account_id) == 2


async def test_wrong_confirmation_name_changes_nothing(sessions):
    async with sessions() as db:
        account = await make_account(db, simplefin_id="sf-1")
        account_id, account_name = account.id, account.name  # rollback expires ORM objects
        with pytest.raises(AccountDeletionError) as exc:
            await delete_account(db, account_id, "old checking")
        assert exc.value.status_code == 400
        assert await db.get(Account, account_id) is not None
        assert await count(db, DeletedSimpleFINAccount) == 0


async def test_sync_does_not_recreate_deleted_account(sessions):
    async with sessions() as db:
        account = await make_account(db, simplefin_id="sf-1")
        await delete_account(db, account.id, account.name)

    feed = SimpleFINAccount(
        id="sf-1", name="Old Checking", org_name="Test Bank", balance=Decimal("5"),
        available_balance=None, balance_date=datetime(2026, 11, 1), currency="USD",
        transactions=[SimpleFINTransaction(id="t1", posted=datetime(2026, 11, 1),
                                           amount=Decimal("-1"), description="Coffee")],
    )
    client = AsyncMock()
    client.fetch_accounts.return_value = [feed]
    async with sessions() as db:
        stats = await SyncService(db, client).sync_all()
        assert stats["accounts_created"] == 0
        assert stats["accounts_failed"] == 0
        assert stats["transactions_created"] == 0
        assert await count(db, Account) == 0
        assert await count(db, Transaction) == 0


async def test_delete_routes_preview_refuse_and_delete(sessions):
    async with sessions() as db:
        active = await make_account(db, name="Active", is_active=True)
        inactive = await make_account(db, simplefin_id="sf-1")
    client = client_for(sessions)

    page = client.get(f"/accounts/{inactive.id}/delete")
    assert page.status_code == 200
    assert "What will be permanently deleted" in page.text
    assert "Current totals don&#39;t change" in page.text or "Current totals don't change" in page.text
    assert "SimpleFIN won" in page.text
    assert 'name="confirm_name"' in page.text

    blocked = client.get(f"/accounts/{active.id}/delete")
    assert "still enabled" in blocked.text
    assert 'name="confirm_name"' not in blocked.text
    refused = client.post(f"/accounts/{active.id}/delete", data={"confirm_name": "Active"},
                          follow_redirects=False)
    assert refused.status_code == 409

    mismatch = client.post(f"/accounts/{inactive.id}/delete", data={"confirm_name": "nope"},
                           follow_redirects=False)
    assert mismatch.status_code == 400
    assert "doesn" in mismatch.text

    done = client.post(f"/accounts/{inactive.id}/delete", data={"confirm_name": "Old Checking"},
                       follow_redirects=False)
    assert done.status_code == 303
    assert done.headers["location"] == "/accounts"
    assert client.get(f"/accounts/{inactive.id}/delete").status_code == 404
    async with sessions() as db:
        assert await db.get(Account, active.id) is not None


def test_delete_routes_reject_bad_ids(sessions):
    client = client_for(sessions)
    assert client.get("/accounts/not-a-uuid/delete").status_code == 404
    assert client.post("/accounts/not-a-uuid/delete", data={"confirm_name": "x"}).status_code == 404
    assert client.post(f"/accounts/{uuid.uuid4()}/delete", data={"confirm_name": "x"}).status_code == 404


async def test_csv_export_can_filter_to_one_account(sessions):
    async with sessions() as db:
        first = await make_account(db, name="First")
        await make_account(db, name="Second")
    client = client_for(sessions)

    everything = client.get("/reports/export/transactions")
    assert everything.text.count("First") == 2 and everything.text.count("Second") == 2

    one = client.get(f"/reports/export/transactions?account_id={first.id}")
    assert one.status_code == 200
    assert one.text.count("First") == 2
    assert "Second" not in one.text


TSP_STORED_NAME = "Thrift Savings Plan  Uniformed Services (Merged)"  # double space from SimpleFIN


@pytest.mark.parametrize(
    "typed",
    [
        "Thrift Savings Plan Uniformed Services (Merged)",  # what the browser shows
        "Thrift Savings Plan Uniformed Services (Merged)",  # non-breaking space
        "Thrift Savings Plan Uniformed​ Services (Merged)",  # zero-width space
        "  Thrift Savings Plan  Uniformed Services (Merged)  ",
    ],
)
async def test_confirmation_ignores_invisible_whitespace_differences(sessions, typed):
    async with sessions() as db:
        account = await make_account(db, name=TSP_STORED_NAME, account_type=AccountType.INVESTMENT)
        account_id = account.id
        await delete_account(db, account_id, typed)
        assert await db.get(Account, account_id) is None


@pytest.mark.parametrize(
    "typed",
    [
        "thrift savings plan uniformed services (merged)",  # case still matters
        "Thrift Savings Plan Uniformed Services",  # missing "(Merged)"
        "Thrift Savings PlanUniformed Services (Merged)",  # removed a space entirely
    ],
)
async def test_confirmation_still_rejects_visible_differences(sessions, typed):
    async with sessions() as db:
        account = await make_account(db, name=TSP_STORED_NAME, account_type=AccountType.INVESTMENT)
        account_id = account.id
        with pytest.raises(AccountDeletionError) as exc:
            await delete_account(db, account_id, typed)
        assert exc.value.status_code == 400
        assert await db.get(Account, account_id) is not None



async def test_delete_route_accepts_name_as_displayed(sessions):
    async with sessions() as db:
        account = await make_account(db, name=TSP_STORED_NAME)
    client = client_for(sessions)
    done = client.post(
        f"/accounts/{account.id}/delete",
        data={"confirm_name": "Thrift Savings Plan Uniformed Services (Merged)"},
        follow_redirects=False,
    )
    assert done.status_code == 303
    async with sessions() as db:
        assert await db.get(Account, account.id) is None
