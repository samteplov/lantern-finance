"""Real PostgreSQL regression tests; never use the application's DATABASE_URL.

Set TEST_DATABASE_URL to an asyncpg URL for a disposable PostgreSQL database.
Each test creates and removes only its own randomly named schema.
"""
import os
import uuid
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from unittest.mock import AsyncMock

import pytest
import pytest_asyncio
from alembic.migration import MigrationContext
from alembic.operations import Operations
from alembic.script import ScriptDirectory
from sqlalchemy import func, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.database import Base
from app.models import Account, AccountType, BalanceSnapshot, Category, CategoryRule, Transaction
from app.services.simplefin import SimpleFINAccount, SimpleFINTransaction
from app.services.sync import SyncService


SCRIPTS = ScriptDirectory(str(Path(__file__).resolve().parents[1] / "alembic"))
MIGRATION = SCRIPTS.get_revision("023").module
NOW = datetime(2026, 9, 19, 12)


@pytest_asyncio.fixture
async def pg_engine():
    url = os.environ.get("TEST_DATABASE_URL")
    if not url:
        pytest.skip("Set TEST_DATABASE_URL to run disposable PostgreSQL tests")
    if not url.startswith("postgresql+asyncpg://"):
        pytest.fail("TEST_DATABASE_URL must use postgresql+asyncpg")
    schema = "sync_test_" + uuid.uuid4().hex
    admin = create_async_engine(url)
    engine = create_async_engine(url, connect_args={"server_settings": {"search_path": schema}})
    async with admin.begin() as conn:
        await conn.execute(text(f'CREATE SCHEMA "{schema}"'))
    try:
        # Test the real historical migration chain, not a lookalike schema.
        for revision in reversed(list(SCRIPTS.walk_revisions(base="base", head="022"))):
            async with engine.begin() as conn:
                await conn.run_sync(run_migration, revision.module.upgrade)
        yield engine
    finally:
        await engine.dispose()
        async with admin.begin() as conn:
            await conn.execute(text(f'DROP SCHEMA "{schema}" CASCADE'))
        await admin.dispose()


def run_migration(conn, fn):
    with Operations.context(MigrationContext.configure(conn)):
        fn()


async def upgrade_023(engine):
    async with engine.begin() as conn:
        await conn.run_sync(run_migration, MIGRATION.upgrade)


async def upgrade(engine):
    """Apply every migration after 022, so sync tests run on the current schema."""
    for revision in reversed(list(SCRIPTS.walk_revisions(base="022", head="heads"))):
        if revision.revision == "022":
            continue
        async with engine.begin() as conn:
            await conn.run_sync(run_migration, revision.module.upgrade)


def sf_account(name, transactions):
    return SimpleFINAccount(
        id=name, name=name, org_name="Test Bank", balance=Decimal("123.45"),
        available_balance=None, balance_date=NOW, currency="USD", transactions=transactions,
    )


def sf_transaction(txn_id, description="Grocery purchase", amount="-12.34"):
    return SimpleFINTransaction(
        id=txn_id, posted=NOW, amount=Decimal(amount), description=description,
    )


async def insert_account(db, name, simplefin_id=None, is_retirement=False):
    """Raw SQL: the ORM Account model describes the head schema (e.g.
    contributions_from_paycheck from 030), which older revisions don't have."""
    account_id = uuid.uuid4()
    await db.execute(text(
        "INSERT INTO accounts (id, name, simplefin_id, account_type, asset_class, is_asset, is_active, "
        "is_manual, show_transactions, is_liquid, is_retirement, created_at, updated_at) "
        "VALUES (:id, :name, :sf, 'other', 'other', true, true, false, true, true, :ret, :now, :now)"
    ), {"id": account_id, "name": name, "sf": simplefin_id, "ret": is_retirement, "now": NOW})
    return account_id


async def snapshot(engine):
    """Compare every stored field in every application table before/after DDL."""
    async with engine.connect() as conn:
        # Only tables that exist at the current revision; ORDER BY 1 because a
        # few tables are keyed by something other than "id".
        return {
            table: (await conn.execute(text(f'SELECT * FROM "{table}" ORDER BY 1'))).all()
            for table in sorted(Base.metadata.tables)
            if await conn.scalar(text("SELECT to_regclass(:t)"), {"t": table}) is not None
        }


async def constraints(engine):
    async with engine.connect() as conn:
        return set((await conn.execute(text(
            "SELECT conname FROM pg_constraint WHERE conrelid = 'transactions'::regclass"
        ))).scalars())


@pytest.mark.asyncio
async def test_migration_preserves_all_existing_fields_and_can_downgrade(pg_engine):
    sessions = async_sessionmaker(pg_engine, expire_on_commit=False)
    async with sessions() as db:
        account_id = await insert_account(db, "Existing", "existing")
        category = Category(name="Manual category")
        db.add(category)
        await db.flush()
        # Raw SQL: the ORM Transaction model describes the head schema (e.g.
        # category_locked from 028), which doesn't exist yet at revision 022.
        txn_sql = text(
            "INSERT INTO transactions (id, account_id, simplefin_id, date, amount, description, "
            "clean_description, category_id, auto_categorized, is_hidden, is_transfer, created_at) "
            "VALUES (:id, :a, :sf, :d, :amt, :desc, :clean, :cat, false, :hidden, :transfer, :created)"
        )
        for sf_id, amount, desc, clean, cat, flag in [
            ("bank-id", "-15.25", "Original", "Edited", category.id, True),
            (None, "1.00", "Manual 1", None, None, False),
            (None, "2.00", "Manual 2", None, None, False),
        ]:
            await db.execute(txn_sql, {
                "id": uuid.uuid4(), "a": account_id, "sf": sf_id, "d": NOW.date(), "amt": Decimal(amount),
                "desc": desc, "clean": clean, "cat": cat, "hidden": flag, "transfer": flag, "created": NOW,
            })
        db.add(BalanceSnapshot(account_id=account_id, date=NOW.date(), balance=Decimal("300.00")))
        await db.commit()
    before = await snapshot(pg_engine)
    await upgrade_023(pg_engine)
    assert await snapshot(pg_engine) == before
    names = await constraints(pg_engine)
    assert "uq_transaction_account_simplefin" in names
    assert "transactions_simplefin_id_key" not in names
    async with pg_engine.begin() as conn:
        await conn.run_sync(run_migration, MIGRATION.downgrade)
    assert await snapshot(pg_engine) == before
    assert "transactions_simplefin_id_key" in await constraints(pg_engine)


@pytest.mark.asyncio
async def test_account_scoped_ids_idempotency_and_manual_edits(pg_engine):
    await upgrade(pg_engine)
    sessions = async_sessionmaker(pg_engine, expire_on_commit=False)
    client = AsyncMock()
    client.fetch_accounts.return_value = [
        sf_account("Checking", [sf_transaction("shared-id")]),
        sf_account("Savings", [sf_transaction("shared-id", amount="45.67")]),
    ]
    async with sessions() as db:
        stats = await SyncService(db, client).sync_all()
        assert stats["accounts_failed"] == 0
        assert stats["transactions_created"] == 2
        txns = (await db.scalars(select(Transaction).order_by(Transaction.amount))).all()
        assert [t.amount for t in txns] == [Decimal("-12.34"), Decimal("45.67")]
        category = Category(name="User override")
        db.add(category)
        await db.flush()
        txns[0].category_id = category.id
        txns[0].clean_description = "User description"
        txns[0].is_hidden = True
        txns[0].is_transfer = True
        txns[0].auto_categorized = False
        for description in ("Manual A", "Manual B"):
            db.add(Transaction(account_id=txns[0].account_id, date=NOW.date(),
                               amount=Decimal("1"), description=description))
        await db.commit()
    before = (await snapshot(pg_engine))["transactions"]
    async with sessions() as db:
        stats = await SyncService(db, client).sync_all()
    assert stats["accounts_failed"] == 0
    assert stats["transactions_created"] == 0
    assert stats["transactions_skipped"] == 2
    assert (await snapshot(pg_engine))["transactions"] == before

    # The database still rejects duplicates within one account, even when a
    # caller bypasses the importer's ON CONFLICT handling.
    async with sessions() as db:
        existing = await db.scalar(select(Transaction).where(Transaction.simplefin_id == "shared-id").limit(1))
        db.add(Transaction(account_id=existing.account_id, simplefin_id="shared-id",
                           date=NOW.date(), amount=Decimal("99"), description="Duplicate"))
        with pytest.raises(IntegrityError):
            await db.commit()
        await db.rollback()
    assert (await snapshot(pg_engine))["transactions"] == before

    # An unsafe downgrade must fail atomically, retaining all data and constraints.
    before = await snapshot(pg_engine)
    with pytest.raises(IntegrityError):
        async with pg_engine.begin() as conn:
            await conn.run_sync(run_migration, MIGRATION.downgrade)
    assert await snapshot(pg_engine) == before
    assert "uq_transaction_account_simplefin" in await constraints(pg_engine)
    assert "transactions_simplefin_id_key" not in await constraints(pg_engine)


@pytest.mark.asyncio
@pytest.mark.parametrize("failed_index", [0, 1, 2])
async def test_database_failure_is_isolated_and_retry_recovers(pg_engine, failed_index):
    await upgrade(pg_engine)
    sessions = async_sessionmaker(pg_engine, expire_on_commit=False)
    names = ["Checking A", "Checking B", "Checking C"]
    async with sessions() as db:
        category = Category(name="Groceries")
        db.add(category)
        await db.flush()
        db.add(CategoryRule(category_id=category.id, pattern="grocery", match_type="contains",
                            is_exclusion=False, priority=100))
        accounts = [Account(name=name, simplefin_id=name) for name in names]
        db.add_all(accounts)
        await db.flush()
        for account in accounts:
            db.add(BalanceSnapshot(account_id=account.id, date=NOW.date(), balance=Decimal("99")))
        await db.commit()

    feed = [sf_account(name, [sf_transaction("first")]) for name in names]
    # Real DB error after a successful insert within the failing account.
    # Its long error text also exercises the VARCHAR(500) error-reporting limit.
    feed[failed_index].transactions.append(sf_transaction("bad", description="x" * 501))
    client = AsyncMock()
    client.fetch_accounts.return_value = feed
    async with sessions() as db:
        stats = await SyncService(db, client).sync_all()
    assert stats["accounts_updated"] == 2
    assert stats["accounts_failed"] == 1
    assert stats["transactions_created"] == 2
    assert stats["balances_recorded"] == 2
    async with sessions() as db:
        accounts = (await db.scalars(select(Account).order_by(Account.name))).all()
        for i, account in enumerate(accounts):
            txns = (await db.scalars(select(Transaction).where(Transaction.account_id == account.id))).all()
            balance = await db.scalar(select(BalanceSnapshot.balance).where(BalanceSnapshot.account_id == account.id))
            if i == failed_index:
                assert txns == []
                assert balance == Decimal("99")
                assert account.last_synced_at is None
                assert account.last_balance_date is None
                assert 0 < len(account.last_sync_error) <= 500
            else:
                assert len(txns) == 1
                assert txns[0].category_id is not None
                assert balance == Decimal("123.45")
                assert account.last_synced_at is not None
                assert account.last_balance_date == NOW.date()  # C-16: the bank's as-of date
                assert account.last_sync_error is None

    feed[failed_index].transactions.pop()
    async with sessions() as db:
        stats = await SyncService(db, client).sync_all()
    assert stats["accounts_failed"] == 0
    assert stats["transactions_created"] == 1
    assert stats["transactions_skipped"] == 2
    async with sessions() as db:
        assert len((await db.scalars(select(Transaction))).all()) == 3
        assert all(error is None for error in (await db.scalars(select(Account.last_sync_error))))


@pytest.mark.asyncio
async def test_flush_failure_does_not_count_or_leave_new_account(pg_engine):
    await upgrade(pg_engine)
    sessions = async_sessionmaker(pg_engine, expire_on_commit=False)
    client = AsyncMock()
    client.fetch_accounts.return_value = [
        sf_account("Checking A", [sf_transaction("one")]),
        sf_account("Checking B", [sf_transaction("two")]),
        sf_account("Checking C", [sf_transaction("three")]),
    ]

    class FlushFailureSync(SyncService):
        async def _sync_account(self, account):
            stats = await super()._sync_account(account)
            if account.id == "Checking B":
                # Fails on the implicit flush when the savepoint exits, after
                # _sync_account has returned success stats to its caller.
                self.db.add(Account(name=None))
            return stats

    async with sessions() as db:
        stats = await FlushFailureSync(db, client).sync_all()
    assert stats["accounts_created"] == 2
    assert stats["accounts_failed"] == 1
    assert stats["transactions_created"] == 2
    async with sessions() as db:
        assert set(await db.scalars(select(Account.name))) == {"Checking A", "Checking C"}
        assert len((await db.scalars(select(Transaction))).all()) == 2


@pytest.mark.asyncio
@pytest.mark.parametrize("overlap", [True, False])
async def test_account_merge_preserves_transactions(pg_engine, overlap):
    from app.routers.accounts import merge_account

    await upgrade(pg_engine)
    sessions = async_sessionmaker(pg_engine, expire_on_commit=False)
    async with sessions() as db:
        source = Account(name="Source", is_manual=True, account_type=AccountType.CHECKING)
        target = Account(name="Target", is_manual=True, account_type=AccountType.CHECKING)
        db.add_all([source, target])
        await db.flush()
        source_id, target_id = source.id, target.id
        db.add_all([
            Transaction(account_id=source_id, simplefin_id="shared", date=NOW.date(),
                        amount=Decimal("1"), description="Source transaction"),
            Transaction(account_id=target_id, simplefin_id="shared" if overlap else "different",
                        date=NOW.date(), amount=Decimal("2"), description="Target transaction"),
        ])
        await db.commit()
    before = await snapshot(pg_engine)
    async with sessions() as db:
        response = await merge_account(None, str(source_id), str(target_id), db)
    if overlap:
        assert response.status_code == 409
        assert await snapshot(pg_engine) == before
    else:
        assert response.status_code == 303
        async with sessions() as db:
            transactions = (await db.scalars(select(Transaction))).all()
            assert len(transactions) == 2
            assert all(txn.account_id == target_id for txn in transactions)
            assert sorted(txn.amount for txn in transactions) == [Decimal("1"), Decimal("2")]


@pytest.mark.asyncio
async def test_manual_account_is_untouched_by_sync(pg_engine):
    await upgrade(pg_engine)
    sessions = async_sessionmaker(pg_engine, expire_on_commit=False)
    async with sessions() as db:
        account = Account(name="My manual name", simplefin_id="manual", is_manual=True)
        db.add(account)
        await db.flush()
        db.add(BalanceSnapshot(account_id=account.id, date=NOW.date(), balance=Decimal("456")))
        await db.commit()
    before = await snapshot(pg_engine)
    client = AsyncMock()
    client.fetch_accounts.return_value = [sf_account("manual", [sf_transaction("unused")])]
    async with sessions() as db:
        stats = await SyncService(db, client).sync_all()
    assert stats["accounts_failed"] == 0
    assert stats["accounts_updated"] == 0
    assert stats["transactions_created"] == 0
    assert stats["balances_recorded"] == 0
    assert await snapshot(pg_engine) == before


@pytest.mark.asyncio
async def test_sync_keeps_user_account_name_and_disabled_state(pg_engine):
    """Regression (ROADMAP P0-1): sync used to reset the name to the bank's and
    re-enable disabled accounts, putting them back into every total."""
    await upgrade(pg_engine)
    sessions = async_sessionmaker(pg_engine, expire_on_commit=False)
    client = AsyncMock()
    client.fetch_accounts.return_value = [
        sf_account("renamed", [sf_transaction("r1")]),
        sf_account("disabled", [sf_transaction("d1")]),
    ]
    async with sessions() as db:
        stats = await SyncService(db, client).sync_all()
        assert stats["accounts_created"] == 2
        accounts = {a.simplefin_id: a for a in (await db.scalars(select(Account))).all()}
        # New accounts still start with the bank's name and enabled.
        assert accounts["renamed"].name == "renamed"
        assert all(a.is_active for a in accounts.values())
        accounts["renamed"].name = "My Checking"
        accounts["disabled"].is_active = False
        await db.commit()

    client.fetch_accounts.return_value = [
        sf_account("renamed", [sf_transaction("r1"), sf_transaction("r2")]),
        sf_account("disabled", [sf_transaction("d1"), sf_transaction("d2")]),
    ]
    for account in client.fetch_accounts.return_value:
        account.org_name = "Renamed Bank"
    async with sessions() as db:
        stats = await SyncService(db, client).sync_all()
    assert stats["accounts_failed"] == 0
    assert stats["accounts_updated"] == 2
    async with sessions() as db:
        accounts = {a.simplefin_id: a for a in (await db.scalars(select(Account))).all()}
        assert accounts["renamed"].name == "My Checking"
        assert accounts["renamed"].is_active is True
        assert accounts["disabled"].is_active is False
        # Sync still owns the bank-side fields and keeps importing history.
        assert {a.institution for a in accounts.values()} == {"Renamed Bank"}
        disabled_txns = await db.scalar(
            select(func.count()).select_from(Transaction)
            .where(Transaction.account_id == accounts["disabled"].id)
        )
        assert disabled_txns == 2
        assert accounts["disabled"].last_synced_at is not None


async def table_counts(engine):
    async with engine.connect() as conn:
        return {
            table: await conn.scalar(text(f'SELECT count(*) FROM "{table}"'))
            for table in sorted(Base.metadata.tables)
        }


@pytest.mark.asyncio
async def test_account_delete_removes_only_its_rows_and_resync_skips_it(pg_engine):
    from datetime import date as date_
    from app.models import (
        DeletedSimpleFINAccount, Holding, Property, PropertyTransaction, RecurringCashFlow,
    )
    from app.services.account_deletion import AccountDeletionError, delete_account

    await upgrade(pg_engine)
    sessions = async_sessionmaker(pg_engine, expire_on_commit=False)
    async with sessions() as db:
        keeper = Account(name="Keeper", simplefin_id="keep", is_active=True)
        doomed = Account(name="Doomed", simplefin_id="gone", is_active=False, is_manual=True)
        linked = Account(name="Linked", is_active=False, is_manual=True)
        db.add_all([keeper, doomed, linked])
        await db.flush()
        for account in (keeper, doomed, linked):
            db.add_all([
                Transaction(account_id=account.id, simplefin_id="t1", date=NOW.date(),
                            amount=Decimal("-5"), description="Coffee"),
                BalanceSnapshot(account_id=account.id, date=NOW.date(), balance=Decimal("10")),
                Holding(account_id=account.id, ticker="VTI", shares=Decimal("1")),
                RecurringCashFlow(account_id=account.id, name="Rent", amount=Decimal("-1"),
                                  frequency="monthly", next_date=date_(2027, 1, 1)),
            ])
        prop = Property(name="Duplex", address="1 Main", city="Town", state="NY", zip_code="1")
        db.add(prop)
        await db.flush()
        linked_txn = await db.scalar(select(Transaction.id).where(Transaction.account_id == linked.id))
        db.add(PropertyTransaction(transaction_id=linked_txn, property_id=prop.id))
        await db.commit()
        doomed_id, linked_id, keeper_id = doomed.id, linked.id, keeper.id

    # A blocked delete leaves every table exactly as it was.
    before = await table_counts(pg_engine)
    async with sessions() as db:
        with pytest.raises(AccountDeletionError):
            await delete_account(db, linked_id, "Linked")
    assert await table_counts(pg_engine) == before

    async with sessions() as db:
        await delete_account(db, doomed_id, "Doomed")
    after = await table_counts(pg_engine)
    for table in ("accounts", "transactions", "balance_snapshots", "holdings", "recurring_cash_flows"):
        assert after[table] == before[table] - 1, table
    assert after["deleted_simplefin_accounts"] == 1
    assert after["property_transactions"] == before["property_transactions"]

    client = AsyncMock()
    client.fetch_accounts.return_value = [
        sf_account("gone", [sf_transaction("t1"), sf_transaction("t-new")]),
        sf_account("keep", [sf_transaction("t2")]),
    ]
    async with sessions() as db:
        stats = await SyncService(db, client).sync_all()
    assert stats["accounts_failed"] == 0
    assert stats["accounts_created"] == 0
    assert stats["transactions_created"] == 1  # only keeper's new transaction
    async with sessions() as db:
        assert await db.scalar(select(Account).where(Account.simplefin_id == "gone")) is None
        assert (await db.get(Account, keeper_id)) is not None


@pytest.mark.asyncio
async def test_deleted_accounts_migration_downgrades(pg_engine):
    await upgrade(pg_engine)
    module = SCRIPTS.get_revision("027").module
    async with pg_engine.begin() as conn:
        await conn.run_sync(run_migration, module.downgrade)
        exists = await conn.scalar(text("SELECT to_regclass('deleted_simplefin_accounts')"))
    assert exists is None
    async with pg_engine.begin() as conn:
        await conn.run_sync(run_migration, module.upgrade)
        assert await conn.scalar(text("SELECT to_regclass('deleted_simplefin_accounts')")) is not None


async def upgrade_to(engine, head):
    """Apply migrations after 022 up to and including `head`."""
    for revision in reversed(list(SCRIPTS.walk_revisions(base="022", head=head))):
        if revision.revision == "022":
            continue
        async with engine.begin() as conn:
            await conn.run_sync(run_migration, revision.module.upgrade)


@pytest.mark.asyncio
async def test_category_locked_migration_is_additive_and_downgrades(pg_engine):
    await upgrade_to(pg_engine, "027")
    sessions = async_sessionmaker(pg_engine, expire_on_commit=False)
    async with sessions() as db:
        account_id = await insert_account(db, "Checking")
        category = Category(name="Groceries")
        db.add(category)
        await db.commit()
        category_id = category.id
    rows = [
        # (simplefin_id, category, auto_categorized): hand-set, auto, uncategorized
        ("hand", category_id, False),
        ("auto", category_id, True),
        ("none", None, False),
    ]
    # Raw SQL: the ORM Transaction model already includes category_locked.
    async with pg_engine.begin() as conn:
        for sf_id, cat, auto in rows:
            await conn.execute(text(
                "INSERT INTO transactions (id, account_id, simplefin_id, date, amount, description, "
                "category_id, auto_categorized, is_transfer, is_hidden, created_at) "
                "VALUES (:id, :a, :sf, :d, -1, :sf, :c, :auto, false, false, :created)"
            ), {"id": uuid.uuid4(), "a": account_id, "sf": sf_id, "d": NOW.date(), "c": cat,
                "auto": auto, "created": NOW})
    before = await snapshot(pg_engine)

    module = SCRIPTS.get_revision("028").module
    async with pg_engine.begin() as conn:
        await conn.run_sync(run_migration, module.upgrade)
    async with pg_engine.connect() as conn:
        locked = (await conn.execute(text(
            "SELECT simplefin_id, category_locked FROM transactions ORDER BY simplefin_id"
        ))).all()
        # Existing rows are all unlocked, so rule re-runs behave exactly as before.
        assert locked == [("auto", False), ("hand", False), ("none", False)]
        # ADD COLUMN appends category_locked last; every pre-existing column is unchanged.
        columns = (await conn.execute(text(
            "SELECT column_name FROM information_schema.columns "
            "WHERE table_name = 'transactions' AND table_schema = current_schema() ORDER BY ordinal_position"
        ))).scalars().all()
        assert columns[-1] == "category_locked"
        old_columns = [row[:-1] for row in (await conn.execute(text(
            'SELECT * FROM "transactions" ORDER BY 1'
        ))).all()]
    assert old_columns == before["transactions"]

    async with pg_engine.begin() as conn:
        await conn.run_sync(run_migration, module.downgrade)
    assert await snapshot(pg_engine) == before


async def transaction_indexes(engine):
    async with engine.connect() as conn:
        rows = await conn.execute(text(
            "SELECT indexname, indexdef FROM pg_indexes "
            "WHERE tablename = 'transactions' AND schemaname = current_schema()"
        ))
        return dict(rows.all())


@pytest.mark.asyncio
async def test_query_indexes_migration_is_additive_and_downgrades(pg_engine):
    """PERF-4: 029 only adds two indexes; data and other indexes are untouched."""
    await upgrade_to(pg_engine, "028")
    sessions = async_sessionmaker(pg_engine, expire_on_commit=False)
    async with sessions() as db:
        account_id = await insert_account(db, "Checking")
        category = Category(name="Groceries")
        db.add(category)
        await db.commit()
        category_id = category.id
    # Raw SQL: the ORM Transaction model has columns added after 028 (033 notes).
    async with pg_engine.begin() as conn:
        await conn.execute(text(
            "INSERT INTO transactions (id, account_id, simplefin_id, date, amount, description, "
            "category_id, auto_categorized, is_transfer, is_hidden, category_locked, created_at) "
            "VALUES (:id, :a, 't1', :d, -5, 'Coffee', :c, false, false, false, false, :created)"
        ), {"id": uuid.uuid4(), "a": account_id, "d": NOW.date(), "c": category_id, "created": NOW})
    before_rows = await snapshot(pg_engine)
    before = await transaction_indexes(pg_engine)
    assert "ix_transactions_category_id" not in before

    module = SCRIPTS.get_revision("029").module
    async with pg_engine.begin() as conn:
        await conn.run_sync(run_migration, module.upgrade)
    after = await transaction_indexes(pg_engine)
    assert set(after) - set(before) == {"ix_transactions_category_id", "ix_transactions_account_id_date"}
    assert {k: after[k] for k in before} == before  # ix_transactions_account_id etc. kept
    assert "(category_id)" in after["ix_transactions_category_id"]
    assert "(account_id, date)" in after["ix_transactions_account_id_date"]
    assert await snapshot(pg_engine) == before_rows

    # Re-running is harmless, and downgrade removes exactly the two new indexes.
    async with pg_engine.begin() as conn:
        await conn.run_sync(run_migration, module.upgrade)
        await conn.run_sync(run_migration, module.downgrade)
    assert await transaction_indexes(pg_engine) == before
    assert await snapshot(pg_engine) == before_rows


@pytest.mark.asyncio
async def test_sync_transfer_detection(pg_engine):
    """C-12: payment apps count, card payments don't, and a rule with an
    investment flow type wins over a "transfer" description."""
    await upgrade(pg_engine)
    sessions = async_sessionmaker(pg_engine, expire_on_commit=False)
    async with sessions() as db:
        contribution = Category(name="HYSA Contribution", include_in_income=False, include_in_spending=False,
                                investment_flow_type=Category.INVESTMENT_FLOW_CONTRIBUTION)
        withdrawal = Category(name="HYSA Withdrawal", include_in_income=False, include_in_spending=False,
                              investment_flow_type=Category.INVESTMENT_FLOW_WITHDRAWAL)
        dining = Category(name="Dining")
        db.add_all([contribution, withdrawal, dining])
        await db.flush()
        db.add_all([
            # matches both sides of a HYSA deposit: only the HYSA side may count
            CategoryRule(category_id=contribution.id, pattern="online transfer", match_type="contains"),
            CategoryRule(category_id=withdrawal.id, pattern="transfer to chk", match_type="contains", priority=50),
            # a normal category does not override the transfer description
            CategoryRule(category_id=dining.id, pattern="online transfer 99", match_type="contains", priority=10),
        ])
        await db.commit()

    client = AsyncMock()
    client.fetch_accounts.return_value = [
        sf_account("Everyday Checking", [
            sf_transaction("venmo", "VENMO *DINNER", "-60.00"),
            sf_transaction("paypal", "PAYPAL *SPOTIFY", "-11.99"),
            sf_transaction("autopay", "CHASE CREDIT CRD AUTOPAY", "-640.00"),
            sf_transaction("geico", "GEICO AUTOPAY", "-120.00"),
            sf_transaction("to-sav", "ONLINE TRANSFER TO SAV 1234", "-500.00"),
            sf_transaction("fee", "WIRE TRANSFER FEE", "-15.00"),
            sf_transaction("dining-rule", "ONLINE TRANSFER 99", "-40.00"),
        ]),
        sf_account("Rewards Visa Card", [
            sf_transaction("card-pay", "PAYMENT THANK YOU", "640.00"),
            sf_transaction("refund", "AMAZON REFUND", "20.00"),
        ]),
        sf_account("HYSA Savings", [
            sf_transaction("hysa-in", "ONLINE TRANSFER FROM CHK 5678", "500.00"),
            sf_transaction("hysa-out", "ONLINE TRANSFER TO CHK 5678", "-200.00"),
            sf_transaction("hysa-other", "INTERNAL TRANSFER", "-50.00"),
        ]),
    ]
    async with sessions() as db:
        stats = await SyncService(db, client).sync_all()
        assert stats["accounts_failed"] == 0
        flags = dict((await db.execute(select(Transaction.simplefin_id, Transaction.is_transfer))).all())
        # the count shown after a sync matches the rows it flagged
        assert stats["transfers_flagged"] == sum(flags.values()) == 5
        categories = dict((await db.execute(
            select(Transaction.simplefin_id, Category.name).join(Category, Transaction.category_id == Category.id)
        )).all())
    assert flags == {
        "venmo": False, "paypal": False,          # payment apps now count
        "autopay": True, "card-pay": True,        # both sides of a card payment
        "geico": False, "refund": False,          # a bill and a refund are not
        "to-sav": True,                           # checking side stays flagged, even
                                                  # though the contribution rule matched
        "fee": False,                             # a fee is a charge, not a transfer
        "dining-rule": True,                      # a normal category doesn't override
        "hysa-in": False, "hysa-out": False,      # rules with a flow type win
        "hysa-other": True,                       # no rule: still a transfer
    }
    assert categories["hysa-in"] == "HYSA Contribution"
    assert categories["hysa-out"] == "HYSA Withdrawal"
    assert categories["to-sav"] == "HYSA Contribution"


@pytest.mark.asyncio
async def test_card_payment_counts_when_the_card_is_not_synced(pg_engine):
    """Without a card account, the checking-side payment is the only record of
    that spending, so it isn't flagged (C-12)."""
    await upgrade(pg_engine)
    sessions = async_sessionmaker(pg_engine, expire_on_commit=False)
    checking_only = AsyncMock()
    checking_only.fetch_accounts.return_value = [sf_account("Everyday Checking", [
        sf_transaction("amex", "AMEX EPAYMENT ACH PMT", "-300.00"),
    ])]
    async with sessions() as db:
        await SyncService(db, checking_only).sync_all()
        assert await db.scalar(select(Transaction.is_transfer).where(Transaction.simplefin_id == "amex")) is False

    # Once a card is synced, new payments are flagged; the earlier row is kept.
    with_card = AsyncMock()
    with_card.fetch_accounts.return_value = [
        sf_account("Everyday Checking", [
            sf_transaction("amex", "AMEX EPAYMENT ACH PMT", "-300.00"),
            sf_transaction("amex-2", "AMEX EPAYMENT ACH PMT", "-250.00"),
        ]),
        sf_account("Platinum Credit Card", [sf_transaction("pay", "PAYMENT RECEIVED THANK YOU", "250.00")]),
    ]
    async with sessions() as db:
        await SyncService(db, with_card).sync_all()
        flags = dict((await db.execute(select(Transaction.simplefin_id, Transaction.is_transfer))).all())
    assert flags == {"amex": False, "amex-2": True, "pay": True}

    # A disabled card account doesn't count: its purchases are out of the totals.
    async with sessions() as db:
        card = await db.scalar(select(Account).where(Account.simplefin_id == "Platinum Credit Card"))
        card.is_active = False
        await db.commit()
    with_card.fetch_accounts.return_value[0].transactions.append(
        sf_transaction("amex-3", "AMEX EPAYMENT ACH PMT", "-90.00"))
    async with sessions() as db:
        await SyncService(db, with_card).sync_all()
        assert await db.scalar(select(Transaction.is_transfer).where(Transaction.simplefin_id == "amex-3")) is False


@pytest.mark.asyncio
async def test_resync_never_changes_existing_transfer_flags(pg_engine):
    """C-12 applies to new rows only: rows synced earlier keep their flags."""
    await upgrade(pg_engine)
    sessions = async_sessionmaker(pg_engine, expire_on_commit=False)
    client = AsyncMock()
    client.fetch_accounts.return_value = [sf_account("Everyday Checking", [
        sf_transaction("old-venmo", "VENMO *DINNER", "-60.00"),
        sf_transaction("user-unflagged", "ONLINE TRANSFER TO SAV", "-500.00"),
    ])]
    async with sessions() as db:
        await SyncService(db, client).sync_all()
        rows = {t.simplefin_id: t for t in (await db.scalars(select(Transaction))).all()}
        rows["old-venmo"].is_transfer = True        # as the old regex stored it
        rows["user-unflagged"].is_transfer = False  # the user said it's not a transfer
        await db.commit()
    before = (await snapshot(pg_engine))["transactions"]
    async with sessions() as db:
        stats = await SyncService(db, client).sync_all()
    assert stats["transactions_created"] == 0
    assert stats["transfers_flagged"] == 0  # existing rows aren't counted again
    assert (await snapshot(pg_engine))["transactions"] == before


@pytest.mark.asyncio
async def test_paycheck_migration_backfills_retirement_accounts_and_downgrades(pg_engine):
    """P0-2: 030 adds contributions_from_paycheck, set on exactly the accounts
    marked retirement (the old Net rule), so no total moves on deploy."""
    await upgrade_to(pg_engine, "029")
    sessions = async_sessionmaker(pg_engine, expire_on_commit=False)
    async with sessions() as db:
        await insert_account(db, "TSP", "tsp", is_retirement=True)
        await insert_account(db, "IRA", "ira", is_retirement=True)
        await insert_account(db, "Checking", "chk")
        await db.commit()
    before = await snapshot(pg_engine)

    module = SCRIPTS.get_revision("030").module
    async with pg_engine.begin() as conn:
        await conn.run_sync(run_migration, module.upgrade)
    async with pg_engine.connect() as conn:
        flags = dict((await conn.execute(text(
            "SELECT simplefin_id, contributions_from_paycheck FROM accounts"
        ))).all())
        assert flags == {"tsp": True, "ira": True, "chk": False}
        columns = (await conn.execute(text(
            "SELECT column_name FROM information_schema.columns "
            "WHERE table_name = 'accounts' AND table_schema = current_schema() ORDER BY ordinal_position"
        ))).scalars().all()
        assert columns[-1] == "contributions_from_paycheck"
        old_columns = [row[:-1] for row in (await conn.execute(text('SELECT * FROM "accounts" ORDER BY 1'))).all()]
        assert old_columns == before["accounts"]
        # A new row gets the server default.
        await conn.execute(text(
            "INSERT INTO accounts (id, name, account_type, asset_class, is_asset, is_active, is_manual, "
            "show_transactions, is_liquid, is_retirement, created_at, updated_at) "
            "VALUES (:id, 'New', 'other', 'other', true, true, false, true, true, true, :now, :now)"
        ), {"id": uuid.uuid4(), "now": NOW})
        assert await conn.scalar(text(
            "SELECT contributions_from_paycheck FROM accounts WHERE name = 'New'")) is False
        await conn.rollback()

    async with pg_engine.begin() as conn:
        await conn.run_sync(run_migration, module.downgrade)
    assert await snapshot(pg_engine) == before


@pytest.mark.asyncio
async def test_transaction_notes_migration_is_additive_and_downgrades(pg_engine):
    """UI-16: 033 adds a nullable transactions.notes; existing rows are kept as
    they were, and downgrade() drops only that column."""
    await upgrade_to(pg_engine, "032")
    sessions = async_sessionmaker(pg_engine, expire_on_commit=False)
    async with sessions() as db:
        account_id = await insert_account(db, "Checking")
        await db.commit()
    # Raw SQL: the ORM Transaction model already includes notes.
    async with pg_engine.begin() as conn:
        await conn.execute(text(
            "INSERT INTO transactions (id, account_id, simplefin_id, date, amount, description, "
            "auto_categorized, is_transfer, is_hidden, category_locked, created_at) "
            "VALUES (:id, :a, 'n1', :d, -7.25, 'Coffee', false, false, false, false, :created)"
        ), {"id": uuid.uuid4(), "a": account_id, "d": NOW.date(), "created": NOW})
    before = await snapshot(pg_engine)

    module = SCRIPTS.get_revision("033").module
    async with pg_engine.begin() as conn:
        await conn.run_sync(run_migration, module.upgrade)
    async with pg_engine.connect() as conn:
        assert (await conn.execute(text("SELECT notes FROM transactions"))).scalars().all() == [None]
    async with pg_engine.begin() as conn:
        await conn.execute(text("UPDATE transactions SET notes = 'split with Sam'"))
        await conn.run_sync(run_migration, module.downgrade)
    async with pg_engine.connect() as conn:
        columns = (await conn.execute(text(
            "SELECT column_name FROM information_schema.columns "
            "WHERE table_name = 'transactions' AND table_schema = current_schema()"
        ))).scalars().all()
        assert "notes" not in columns
    assert await snapshot(pg_engine) == before
