"""A category the user picked by hand - including Uncategorized - survives rule re-runs.

Regression for ROADMAP B-15: every rule create/update/delete and "Re-apply Rules"
put a category back on transactions the user had deliberately cleared, because
"user cleared it" and "no rule matched at import" were stored identically.
"""
import uuid
from datetime import date
from decimal import Decimal

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import event
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.database import Base, get_db
from app.models import Account, AccountType, Category, CategoryRule, Transaction
from app.routers.categories import router as categories_router
from app.routers.transactions import router as transactions_router
from app.services.categorizer import Categorizer


@pytest.fixture
async def db(tmp_path):
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path}/lock.db")

    @event.listens_for(engine.sync_engine, "connect")
    def foreign_keys(conn, _):
        conn.execute("PRAGMA foreign_keys=ON")

    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    async with async_sessionmaker(engine, expire_on_commit=False)() as session:
        yield session
    await engine.dispose()


def client_for(db):
    app = FastAPI()
    app.include_router(transactions_router)
    app.include_router(categories_router)

    async def override():
        yield db

    app.dependency_overrides[get_db] = override
    return TestClient(app)


async def seed(db, *descriptions):
    """Groceries category with a WALMART rule, plus auto-categorized transactions."""
    groceries = Category(name="Groceries")
    account = Account(name="Checking", account_type=AccountType.CHECKING)
    db.add_all([groceries, account])
    await db.flush()
    db.add(CategoryRule(category_id=groceries.id, pattern="walmart", match_type=CategoryRule.MATCH_CONTAINS))
    txns = [
        Transaction(account_id=account.id, simplefin_id=f"sf-{i}", date=date(2026, 12, 1),
                    amount=Decimal("-10.00"), description=d)
        for i, d in enumerate(descriptions)
    ]
    db.add_all(txns)
    await db.commit()
    await Categorizer(db).recategorize_all_transactions()
    for txn in txns:
        await db.refresh(txn)
    # Return the id, not the ORM object: reload() expires the session.
    return groceries.id, txns


async def reload(db, txn):
    # The routes share this session, so refresh re-reads the row from the database.
    await db.refresh(txn)
    return txn


async def add_rule(client, category_id, pattern):
    response = client.post(f"/categories/{category_id}/rules", data={"pattern": pattern, "match_type": "contains"})
    assert response.status_code == 200, response.text


async def test_cleared_category_survives_rule_edits_and_reapply(db):
    groceries, (cleared, untouched) = await seed(db, "WALMART SUPERCENTER", "OTHER STORE")
    assert cleared.category_id == groceries and cleared.auto_categorized
    client = client_for(db)

    # The user clears the rule-assigned category on one transaction.
    response = client.put(f"/transactions/{cleared.id}", data={"category_id": ""})
    assert response.status_code == 200
    assert "Reset to Auto" in response.text, "a locked Uncategorized row must offer Reset to Auto"
    cleared = await reload(db, cleared)
    assert cleared.category_id is None and cleared.category_locked

    # Adding any rule re-runs matching across all transactions...
    await add_rule(client, groceries, "other store")
    cleared, untouched = await reload(db, cleared), await reload(db, untouched)
    assert cleared.category_id is None, "rule edit put back a category the user cleared"
    # ...and still categorizes uncategorized rows the user never touched.
    assert untouched.category_id == groceries and not untouched.category_locked

    client.post("/categories/recategorize-all")
    assert (await reload(db, cleared)).category_id is None


async def test_reset_to_auto_releases_the_lock(db):
    groceries, (txn,) = await seed(db, "WALMART SUPERCENTER")
    client = client_for(db)
    client.put(f"/transactions/{txn.id}", data={"category_id": ""})
    assert (await reload(db, txn)).category_locked

    response = client.post(f"/transactions/{txn.id}/reset-category")
    assert response.status_code == 200
    txn = await reload(db, txn)
    assert txn.category_id == groceries and txn.auto_categorized and not txn.category_locked


async def test_toggling_transfer_does_not_lock_category(db):
    # The edit form always posts the current category; only a real change locks.
    groceries, (txn,) = await seed(db, "WALMART SUPERCENTER")
    client = client_for(db)
    client.put(f"/transactions/{txn.id}", data={"category_id": str(groceries), "is_transfer": "true"})
    txn = await reload(db, txn)
    assert txn.is_transfer and txn.auto_categorized and not txn.category_locked


@pytest.mark.parametrize("endpoint", ["/transactions/bulk-update", "/transactions/bulk-categorize"])
async def test_bulk_uncategorize_locks_and_bulk_release_unlocks(db, endpoint):
    groceries, txns = await seed(db, "WALMART A", "WALMART B")
    client = client_for(db)
    ids = [str(t.id) for t in txns]
    value = "__uncategorized__" if endpoint.endswith("bulk-update") else ""
    response = client.post(endpoint, data={"transaction_ids": ids, "category_id": value})
    assert response.status_code == 200
    for txn in txns:
        txn = await reload(db, txn)
        assert txn.category_id is None and txn.category_locked

    await add_rule(client, groceries, "walmart b")
    for txn in txns:
        assert (await reload(db, txn)).category_id is None

    client.post("/transactions/bulk-update", data={"transaction_ids": ids, "category_id": "__release_to_auto__"})
    for txn in txns:
        txn = await reload(db, txn)
        assert txn.category_id == groceries and not txn.category_locked


async def test_manual_category_choice_is_locked_too(db):
    groceries, (txn,) = await seed(db, "OTHER STORE")
    other = Category(name="Household")
    db.add(other)
    await db.commit()
    other_id = other.id
    client = client_for(db)
    client.put(f"/transactions/{txn.id}", data={"category_id": str(other_id)})
    txn = await reload(db, txn)
    assert txn.category_id == other_id and txn.category_locked and not txn.auto_categorized
    await add_rule(client, groceries, "other store")
    assert (await reload(db, txn)).category_id == other_id


async def test_unknown_ids_are_ignored(db):
    await seed(db, "WALMART")
    client = client_for(db)
    response = client.post("/transactions/bulk-update",
                           data={"transaction_ids": [str(uuid.uuid4())], "category_id": "__uncategorized__"})
    assert response.status_code == 200
