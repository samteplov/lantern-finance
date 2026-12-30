""""Refresh from Zillow/Redfin" reports what actually happened (ROADMAP B-7).

The route used to check prop.current_value after the fetch, so a property that
already had a value always got "Value updated", even when the site blocked the
request and nothing changed.
"""
import uuid
from decimal import Decimal
from unittest.mock import AsyncMock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.database import Base, get_db
from app.models import Property, PropertyValueHistory
from app.routers.properties import router
from app.services.property_valuation import PropertyValuationService

ZILLOW_URL = "https://www.zillow.com/homedetails/1-Main/123_zpid/"
ZILLOW_PAGE = '<html><script>x = {{"gdpClientCache": {{"zestimate":{}}}}};</script></html>'


@pytest.fixture
async def db(tmp_path):
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path}/refresh.db")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    async with async_sessionmaker(engine, expire_on_commit=False)() as session:
        yield session
    await engine.dispose()


@pytest.fixture
def fetch(monkeypatch):
    """Stand-in for the HTTP fetch; set .return_value to the page HTML (None = blocked)."""
    mock = AsyncMock(return_value=None)
    monkeypatch.setattr(PropertyValuationService, "_fetch_with_headers", mock)
    return mock


def client_for(db):
    app = FastAPI()
    app.include_router(router)

    async def override():
        yield db

    app.dependency_overrides[get_db] = override
    return TestClient(app)


async def add_property(db, url=ZILLOW_URL, value="500000.00"):
    prop = Property(name="Home", address="1 Main", city="Town", state="NY", zip_code="10000",
                    zillow_url=url, current_value=Decimal(value) if value else None)
    db.add(prop)
    await db.commit()
    return prop


async def history_count(db):
    return await db.scalar(select(func.count()).select_from(PropertyValueHistory))


async def test_blocked_fetch_is_reported_as_a_failure(db, fetch):
    prop = await add_property(db)
    fetch.return_value = None  # Zillow blocked the request

    response = client_for(db).post(f"/properties/{prop.id}/refresh-value")

    assert response.status_code == 200
    assert "Value updated" not in response.text
    assert "alert-error" in response.text
    assert "The value was not changed" in response.text
    assert "Current value: $500,000" in response.text
    await db.refresh(prop)
    assert prop.current_value == Decimal("500000.00")
    assert await history_count(db) == 0


async def test_rejected_estimate_is_reported_as_a_failure(db, fetch):
    prop = await add_property(db)
    fetch.return_value = ZILLOW_PAGE.format(0)  # a "0" estimate is rejected (B-16)

    response = client_for(db).post(f"/properties/{prop.id}/refresh-value")

    assert "Value updated" not in response.text
    assert "The value was not changed" in response.text
    await db.refresh(prop)
    assert prop.current_value == Decimal("500000.00")


async def test_successful_fetch_is_reported_and_saved(db, fetch):
    prop = await add_property(db)
    fetch.return_value = ZILLOW_PAGE.format(612300)

    response = client_for(db).post(f"/properties/{prop.id}/refresh-value")

    assert "Value updated to $612,300" in response.text
    await db.refresh(prop)
    assert prop.current_value == Decimal("612300.00")
    assert prop.zillow_zpid == "123"
    assert await history_count(db) == 1


async def test_property_without_url_says_so(db, fetch):
    prop = await add_property(db, url=None)
    response = client_for(db).post(f"/properties/{prop.id}/refresh-value")
    assert "Add a Zillow or Redfin listing URL first." in response.text
    fetch.assert_not_called()


async def test_unknown_property(db, fetch):
    response = client_for(db).post(f"/properties/{uuid.uuid4()}/refresh-value")
    assert "Property not found." in response.text


async def test_update_property_value_keeps_its_contract(db, fetch):
    """Create/edit still call update_property_value; it returns the property either way."""
    prop = await add_property(db, value=None)
    service = PropertyValuationService(db)

    fetch.return_value = None
    assert (await service.update_property_value(str(prop.id))).id == prop.id
    assert prop.current_value is None

    fetch.return_value = ZILLOW_PAGE.format(450000)
    assert (await service.update_property_value(str(prop.id))).current_value == Decimal("450000.00")

    updated = await service.update_property_value(str(prop.id), value=Decimal("475000.00"))
    assert updated.current_value == Decimal("475000.00")
    assert await history_count(db) == 1  # same day: today's point is replaced (UI-30)
    assert await service.update_property_value(str(uuid.uuid4()), value=Decimal(1)) is None
