"""The Transactions page can show only transfers, or hide them.

Sync marks some new transactions as transfers (left out of every total), and
the sync summary links here so they can be reviewed.
"""
from datetime import date
from decimal import Decimal

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.database import Base, get_db
from app.models import Account, AccountType, Transaction
from app.routers.transactions import router


@pytest.fixture
async def web(tmp_path):
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path}/filter.db")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    async with async_sessionmaker(engine, expire_on_commit=False)() as db:
        checking = Account(name="Checking", account_type=AccountType.CHECKING, is_asset=True, is_active=True)
        db.add(checking)
        await db.flush()
        for i in range(30):  # three pages of transfers at per_page=10
            db.add(Transaction(account_id=checking.id, date=date(2026, 12, 1), amount=Decimal("-1"),
                               description=f"ONLINE TRANSFER {i:02d}", is_transfer=True))
        db.add_all([
            Transaction(account_id=checking.id, date=date(2026, 12, 2), amount=Decimal("-60"),
                        description="VENMO DINNER"),
            Transaction(account_id=checking.id, date=date(2026, 12, 3), amount=Decimal("-15"),
                        description="WIRE TRANSFER FEE"),
        ])
        await db.commit()

        app = FastAPI()
        app.include_router(router)

        async def override():
            yield db

        app.dependency_overrides[get_db] = override
        yield TestClient(app)
    await engine.dispose()


def rows(html):
    return html.count('class="checkbox checkbox-sm txn-select"')


def test_all_types_by_default(web):
    page = web.get("/transactions/?per_page=100")
    assert rows(page.text) == 32
    assert '<option value="only" selected>' not in page.text


def test_transfers_only(web):
    page = web.get("/transactions/?transfer=only&per_page=100")
    assert rows(page.text) == 30
    assert "VENMO DINNER" not in page.text
    assert '<option value="only" selected>Transfers only</option>' in page.text


def test_not_transfers(web):
    page = web.get("/transactions/?transfer=exclude&per_page=100")
    assert rows(page.text) == 2
    assert "VENMO DINNER" in page.text and "WIRE TRANSFER FEE" in page.text
    assert '<option value="exclude" selected>Not transfers</option>' in page.text


@pytest.mark.parametrize("value", ["", "yes", "ONLY", "<script>"])
def test_unknown_values_show_everything(web, value):
    page = web.get("/transactions/", params={"transfer": value, "per_page": 100})
    assert page.status_code == 200
    assert rows(page.text) == 32
    # an ignored value isn't carried into the pagination links
    paged = web.get("/transactions/", params={"transfer": value, "per_page": 10}, headers={"HX-Request": "true"})
    assert "page=2" in paged.text
    assert "transfer=" not in paged.text


def test_filter_is_kept_in_page_links_and_htmx_responses(web):
    page = web.get("/transactions/?transfer=only&per_page=10", headers={"HX-Request": "true"})
    assert rows(page.text) == 10
    assert "transfer=only" in page.text  # pagination links carry the filter
    second = web.get("/transactions/?transfer=only&per_page=10&page=3", headers={"HX-Request": "true"})
    assert rows(second.text) == 10
    assert "VENMO DINNER" not in second.text
