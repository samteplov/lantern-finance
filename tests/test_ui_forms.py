"""Form handling bugs found in the v0.2.0 UI review."""
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.database import Base, get_db
from app.models import Account, AccountType, Category, Transaction
from app.routers import accounts as accounts_router
from app.routers import categories as categories_router
from app.routers import transactions as transactions_router


@pytest.fixture
async def db(tmp_path):
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path}/forms.db")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    async with async_sessionmaker(engine, expire_on_commit=False)() as session:
        yield session
    await engine.dispose()


def client_for(db, router):
    app = FastAPI()
    app.include_router(router)

    async def override():
        yield db

    app.dependency_overrides[get_db] = override
    return TestClient(app)


ACCOUNT_FORM = {"name": "Visa", "account_type": "credit_card", "asset_class": "other", "initial_balance": "250"}


async def test_unticked_asset_box_saves_a_liability(db):
    """An unticked checkbox isn't sent. The create route defaulted is_asset to
    True, so a manual credit card or loan was saved as an asset and added to net
    worth instead of subtracting."""
    response = client_for(db, accounts_router.router).post("/accounts/manual", data=ACCOUNT_FORM)
    assert response.status_code == 200
    account = (await db.execute(select(Account))).scalar_one()
    assert account.is_asset is False


async def test_ticked_asset_box_saves_an_asset(db):
    response = client_for(db, accounts_router.router).post(
        "/accounts/manual", data={**ACCOUNT_FORM, "account_type": "savings", "is_asset": "true"})
    assert response.status_code == 200
    assert (await db.execute(select(Account))).scalar_one().is_asset is True


async def test_manual_transaction_error_comes_back_swappable(db):
    """htmx 1.9 doesn't swap a 4xx: the re-rendered form with its error came back
    as a 400, so the dialog kept the old form and a generic toast appeared."""
    account = Account(name="Cash", account_type=AccountType.CHECKING, is_asset=True, is_manual=True)
    db.add(account)
    await db.commit()
    response = client_for(db, transactions_router.router).post("/transactions/manual", data={
        "account_id": str(account.id), "txn_date": "not-a-date", "description": "Coffee", "amount": "-4.50"})
    assert response.status_code == 200
    assert "alert-error" in response.text
    assert 'value="Coffee"' in response.text      # what was typed is kept
    assert await db.scalar(select(func.count()).select_from(Transaction)) == 0


async def test_account_edit_that_moves_the_row_refreshes_the_page(db):
    """The Accounts page groups rows by type and active state, with subtotals:
    an edit that changes those swapped only the row, leaving it in its old group."""
    account = Account(name="Visa", account_type=AccountType.CREDIT_CARD, is_asset=False, is_active=True)
    db.add(account)
    await db.commit()
    client = client_for(db, accounts_router.router)
    form = {"name": "Visa", "account_type": "credit_card", "asset_class": "other", "is_active": "true"}

    renamed = client.put(f"/accounts/{account.id}", data={**form, "name": "Visa Signature"})
    assert renamed.status_code == 200
    assert "HX-Refresh" not in renamed.headers           # a rename swaps just the row
    assert "Visa Signature" in renamed.text

    retyped = client.put(f"/accounts/{account.id}", data={**form, "account_type": "loan"})
    assert retyped.headers.get("HX-Refresh") == "true"

    deactivated = client.put(f"/accounts/{account.id}", data={**form, "account_type": "loan", "is_active": ""})
    assert deactivated.headers.get("HX-Refresh") == "true"


async def test_account_name_of_spaces_is_refused(db):
    """The browser's `required` lets "   " through: the account showed no name."""
    client = client_for(db, accounts_router.router)
    response = client.post("/accounts/manual", data={**ACCOUNT_FORM, "name": "   "})
    assert response.status_code == 400 and "Name is required." in response.text
    assert await db.scalar(select(func.count()).select_from(Account)) == 0

    client.post("/accounts/manual", data={**ACCOUNT_FORM, "name": "  Visa  "})
    account = (await db.execute(select(Account))).scalar_one()
    assert account.name == "Visa"
    response = client.put(f"/accounts/{account.id}", data={**ACCOUNT_FORM, "name": "   "})
    assert response.status_code == 400
    await db.refresh(account)
    assert account.name == "Visa"


CATEGORY_FORM = {"color": "#6B7280"}


async def test_duplicate_or_blank_category_name_is_refused(db):
    """Two "Groceries" were indistinguishable in every category dropdown."""
    db.add_all([Category(name="Groceries"), Category(name="Dining")])
    await db.commit()
    client = client_for(db, categories_router.router)
    for name in ("Groceries", " groceries ", "   "):
        response = client.post("/categories/", data={**CATEGORY_FORM, "name": name})
        assert response.status_code == 400, name
    assert await db.scalar(select(func.count()).select_from(Category)) == 2

    dining = (await db.execute(select(Category).where(Category.name == "Dining"))).scalar_one()
    assert client.put(f"/categories/{dining.id}", data={**CATEGORY_FORM, "name": "Groceries"}).status_code == 400
    # Its own name (a recolour) and a new unique name are fine.
    assert client.put(f"/categories/{dining.id}", data={"name": "Dining", "color": "#ff0000"}).status_code == 200
    assert client.put(f"/categories/{dining.id}", data={**CATEGORY_FORM, "name": " Restaurants "}).status_code == 200
    await db.refresh(dining)
    assert dining.name == "Restaurants"


async def test_an_existing_duplicate_pair_can_still_be_edited(db):
    """Duplicates made before the check keep working: only a changed name is checked."""
    db.add_all([Category(name="Groceries"), Category(name="Groceries")])
    await db.commit()
    first = (await db.execute(select(Category))).scalars().first()
    response = client_for(db, categories_router.router).put(
        f"/categories/{first.id}", data={"name": "Groceries", "color": "#00ff00"})
    assert response.status_code == 200


async def test_duplicate_category_check_folds_non_ascii_case(db):
    """SQLite's lower() folds only ASCII: the check compares in Python instead."""
    db.add(Category(name="Café"))
    await db.commit()
    response = client_for(db, categories_router.router).post("/categories/", data={**CATEGORY_FORM, "name": "CAFÉ"})
    assert response.status_code == 400
