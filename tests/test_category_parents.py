"""Category parent rules and deleting a parent category.

Regression for ROADMAP B-2: a crafted form could make a category its own
parent, nest it under a subcategory, or point it at a malformed or nonexistent
ID (a foreign-key 500). Deleting a parent already moved its subcategories to the
top level; that test pins the behavior.
"""
import uuid

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import event, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.database import Base, get_db
from app.models import Category, CategoryRule
from app.routers.categories import router as categories_router


@pytest.fixture
async def db(tmp_path):
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path}/categories.db")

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
    app.include_router(categories_router)

    async def override():
        yield db

    app.dependency_overrides[get_db] = override
    return TestClient(app)


async def make(db, name, parent=None):
    category = Category(name=name, parent_id=parent.id if parent else None)
    db.add(category)
    await db.commit()
    return category


def form(name, parent_id=""):
    return {"name": name, "color": "#6B7280", "parent_id": parent_id,
            "investment_flow_type": Category.INVESTMENT_FLOW_NONE}


async def test_deleting_a_parent_keeps_its_subcategories_as_top_level(db):
    food = await make(db, "Food")
    groceries = await make(db, "Groceries", food)
    db.add(CategoryRule(category_id=groceries.id, pattern="walmart", match_type=CategoryRule.MATCH_CONTAINS))
    await db.commit()
    food_id, groceries_id = food.id, groceries.id
    db.expunge_all()

    response = client_for(db).delete(f"/categories/{food_id}")

    assert response.status_code == 200, response.text
    db.expunge_all()
    assert await db.get(Category, food_id) is None
    child = await db.get(Category, groceries_id)
    assert child is not None and child.parent_id is None
    rules = (await db.execute(select(CategoryRule).where(CategoryRule.category_id == groceries_id))).scalars().all()
    assert len(rules) == 1


async def test_category_cannot_be_its_own_parent(db):
    food = await make(db, "Food")
    response = client_for(db).put(f"/categories/{food.id}", data=form("Food", str(food.id)))
    assert response.status_code == 400
    await db.refresh(food)
    assert food.parent_id is None


@pytest.mark.parametrize("parent_id", ["not-a-uuid", str(uuid.UUID(int=7))])
async def test_create_rejects_bad_or_unknown_parent(db, parent_id):
    response = client_for(db).post("/categories/", data=form("Orphan", parent_id))
    assert response.status_code == 400
    assert (await db.execute(select(Category).where(Category.name == "Orphan"))).first() is None


async def test_parent_must_be_top_level(db):
    food = await make(db, "Food")
    groceries = await make(db, "Groceries", food)
    other = await make(db, "Produce")
    client = client_for(db)

    response = client.put(f"/categories/{other.id}", data=form("Produce", str(groceries.id)))
    assert response.status_code == 400

    # A cycle (Food under its own child) is the same rule.
    response = client.put(f"/categories/{food.id}", data=form("Food", str(groceries.id)))
    assert response.status_code == 400


async def test_valid_parent_still_saves(db):
    food = await make(db, "Food")
    other = await make(db, "Produce")
    response = client_for(db).put(f"/categories/{other.id}", data=form("Produce", str(food.id)))
    assert response.status_code == 200
    await db.refresh(other)
    assert other.parent_id == food.id


async def test_a_category_with_subcategories_cant_get_a_parent(db):
    """Food > Groceries, then Food moved under Home, made three levels."""
    food = await make(db, "Food")
    await make(db, "Groceries", food)
    home = await make(db, "Home")
    response = client_for(db).put(f"/categories/{food.id}", data=form("Food", str(home.id)))
    assert response.status_code == 400
    assert "subcategories" in response.text
    await db.refresh(food)
    assert food.parent_id is None
    # Renaming it, with no parent, still works.
    assert client_for(db).put(f"/categories/{food.id}", data=form("Food & Dining")).status_code == 200
