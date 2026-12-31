"""Category flags the totals can't honor are refused and flagged (ROADMAP C-13).

- Income totals only count categories with spending off, so a category with
  both on silently contributes no income. The seeded "Income" category had both
  on (the model defaults), so a fresh install showed $0 income.
- A contribution/match/withdrawal category is counted in Saved & invested; if it
  also counts as spending or income, the same money is counted twice.

Nothing here rewrites saved categories: a conflicting one keeps its flags (and
the totals they produce) until the user edits it.
"""
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.database import Base, get_db
from app.models import Category, CategoryRule
from app.routers.categories import router
from app.services.categorizer import seed_default_categories
from app.template_utils import Jinja2Templates

C, M, W, NONE = "contribution", "employer_match", "withdrawal", "none"


@pytest.mark.parametrize("income, spending, flow, problems", [
    (False, True, NONE, 0),   # ordinary spending category
    (True, False, NONE, 0),   # ordinary income category
    (False, False, NONE, 0),  # transfers and the like
    (True, True, NONE, 1),    # income ignored
    (False, False, C, 0), (False, False, M, 0), (False, False, W, 0),
    (False, True, W, 1),      # a withdrawal counted as spending
    (True, False, C, 1),      # a contribution counted as income
    (True, True, M, 2),
])
def test_flag_conflicts(income, spending, flow, problems):
    assert len(Category.flag_conflicts(income, spending, flow)) == problems


def test_messages_say_what_is_wrong():
    (message,) = Category.flag_conflicts(False, True, W)
    assert message.startswith("A withdrawal category") and "spending" in message
    (message,) = Category.flag_conflicts(True, True, NONE)
    assert "income is ignored" in message


@pytest.fixture
async def db(tmp_path):
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path}/flags.db")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    async with async_sessionmaker(engine, expire_on_commit=False)() as session:
        yield session
    await engine.dispose()


def client_for(db):
    app = FastAPI()
    app.include_router(router)

    async def override():
        yield db

    app.dependency_overrides[get_db] = override
    return TestClient(app)


def form(**flags):
    data = {"name": "HYSA Withdrawal", "color": "#123456", "investment_flow_type": flags.pop("flow", NONE)}
    data.update({key: "true" for key, on in flags.items() if on})
    return data


async def categories(db):
    db.expire_all()
    return (await db.scalars(select(Category))).all()


async def test_create_refuses_conflicting_flags(db):
    web = client_for(db)
    response = web.post("/categories/", data=form(flow=W, include_in_spending=True))
    assert response.status_code == 400
    assert "A withdrawal category" in response.text
    response = web.post("/categories/", data=form(include_in_income=True, include_in_spending=True))
    assert response.status_code == 400
    assert await categories(db) == []


async def test_duplicate_name_message_is_plain_text_as_typed(db):
    """The message echoes the name: as text/plain (never parsed as HTML) and
    unescaped, since the dialog shows it with textContent ("Food & Dining",
    not "Food &amp; Dining")."""
    web = client_for(db)
    for name in ("Food & Dining", '<img src=x onerror=alert(1)>'):
        assert web.post("/categories/", data={**form(), "name": name}).status_code == 200
        response = web.post("/categories/", data={**form(), "name": name})
        assert response.status_code == 400
        assert response.headers["content-type"].startswith("text/plain")
        assert response.text == f"A category named \u201c{name}\u201d already exists."


async def test_create_accepts_consistent_flags(db):
    web = client_for(db)
    assert web.post("/categories/", data=form(flow=W)).status_code == 200
    assert web.post("/categories/", data={**form(include_in_spending=True), "name": "Dining"}).status_code == 200
    saved = {c.name: c for c in await categories(db)}
    assert saved["HYSA Withdrawal"].investment_flow_type == W
    assert not saved["HYSA Withdrawal"].include_in_spending
    assert saved["Dining"].include_in_spending


async def test_existing_conflicting_category_can_still_be_renamed(db):
    """A rename or color change keeps the flags (and history) as they are."""
    category = Category(name="HYSA Withdrawal", include_in_income=False, include_in_spending=True,
                        investment_flow_type=W)
    db.add(category)
    await db.commit()
    web = client_for(db)
    renamed = {**form(flow=W, include_in_spending=True), "name": "Savings Withdrawal", "color": "#abcdef"}
    assert web.put(f"/categories/{category.id}", data=renamed).status_code == 200
    (saved,) = await categories(db)
    assert (saved.name, saved.color, saved.include_in_spending) == ("Savings Withdrawal", "#abcdef", True)


async def test_changing_flags_to_another_conflict_is_refused(db):
    """Changing flags must end in a consistent set; fixing them saves."""
    category = Category(name="HYSA Withdrawal", include_in_income=False, include_in_spending=True,
                        investment_flow_type=W)
    db.add(category)
    await db.commit()
    web = client_for(db)
    response = web.put(f"/categories/{category.id}",
                       data=form(flow=W, include_in_spending=True, include_in_income=True))
    assert response.status_code == 400
    response = web.put(f"/categories/{category.id}", data=form(flow=C, include_in_spending=True))
    assert response.status_code == 400
    (unchanged,) = await categories(db)
    assert (unchanged.include_in_spending, unchanged.include_in_income, unchanged.investment_flow_type) == (
        True, False, W)


    response = web.put(f"/categories/{category.id}", data=form(flow=W))
    assert response.status_code == 200
    (fixed,) = await categories(db)
    assert fixed.include_in_spending is False


async def test_consistent_category_cannot_be_edited_into_a_conflict(db):
    category = Category(name="Dining", include_in_income=False, include_in_spending=True)
    db.add(category)
    await db.commit()
    web = client_for(db)
    response = web.put(f"/categories/{category.id}",
                       data={**form(include_in_spending=True, include_in_income=True), "name": "Dining"})
    assert response.status_code == 400
    (unchanged,) = await categories(db)
    assert unchanged.include_in_income is False


async def test_categories_page_shows_warnings(db):
    db.add_all([
        Category(name="HYSA Withdrawal", include_in_income=False, include_in_spending=True, investment_flow_type=W),
        Category(name="Side Income", include_in_income=True, include_in_spending=True),
        Category(name="Groceries", include_in_income=False, include_in_spending=True),
    ])
    await db.commit()
    page = client_for(db).get("/categories/")
    assert page.status_code == 200
    assert page.text.count("⚠ Check flags") == 2
    assert "A withdrawal category is counted in Saved &amp; invested" in page.text
    assert "its income is ignored" in page.text
    assert "js/category-form.js" in page.text


def test_new_category_form_defaults():
    html = Jinja2Templates(directory="app/templates").get_template("categories/partials/form.html").render(
        category=None, parent_categories=[])
    income = html[html.index('name="include_in_income"'):].split("/>", 1)[0]
    spending = html[html.index('name="include_in_spending"'):].split("/>", 1)[0]
    assert "checked" not in income
    assert "checked" in spending
    assert "data-category-form" in html


async def test_fresh_install_categories_have_consistent_flags(db):
    await seed_default_categories(db)
    seeded = {c.name: c for c in await categories(db)}
    assert (seeded["Income"].include_in_income, seeded["Income"].include_in_spending) == (True, False)
    assert (seeded["Transfer"].include_in_income, seeded["Transfer"].include_in_spending) == (False, False)
    assert (seeded["Groceries"].include_in_income, seeded["Groceries"].include_in_spending) == (False, True)
    assert all(not c.flag_warnings for c in seeded.values())
    transfer_rules = (await db.scalars(
        select(CategoryRule.pattern).where(CategoryRule.category_id == seeded["Transfer"].id))).all()
    assert not {"venmo", "zelle", "paypal"} & set(transfer_rules)


async def test_seeding_never_touches_existing_categories(db):
    db.add(Category(name="Income", include_in_income=True, include_in_spending=True))
    await db.commit()
    await seed_default_categories(db)
    (only,) = await categories(db)
    assert only.include_in_spending is True  # an existing install keeps its settings
