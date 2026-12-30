"""User-entered numbers never store NaN/Infinity or overflow a column (ROADMAP P0-4, P0-3).

Decimal() accepts "NaN" and "Infinity". Postgres stores both in numeric columns,
and every page that later compares or sums them crashes.
"""
from datetime import date
from decimal import Decimal

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.database import Base, get_db
from app.models import (
    Account,
    AccountType,
    Budget,
    Category,
    NetWorthHistory,
    PlanSettings,
    RecurringCashFlow,
)
from app.routers.budgets import router as budgets_router
from app.routers.forecast import router as forecast_router
from app.routers.plan import router as plan_router
from app.routers.settings import _parse_amount
from app.routers.settings import router as settings_router
from app.services.planning import MAX_PROJECTION_YEARS, PlanningService

BAD_NUMBERS = ["NaN", "nan", "sNaN", "Infinity", "-Infinity", "inf", "1e20", "abc"]


@pytest.fixture
async def db(tmp_path):
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path}/parse.db")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    async with async_sessionmaker(engine, expire_on_commit=False)() as session:
        yield session
    await engine.dispose()


def client_for(db, *routers):
    app = FastAPI()
    for router in routers:
        app.include_router(router)

    async def override():
        yield db

    app.dependency_overrides[get_db] = override
    return TestClient(app)


async def count(db, model):
    return await db.scalar(select(func.count()).select_from(model))


# ------------------------------------------------------------------ budgets

@pytest.mark.parametrize("bad", BAD_NUMBERS + ["-5"])
async def test_budget_rejects_bad_amounts(db, bad):
    category = Category(name="Groceries")
    db.add(category)
    await db.commit()
    client = client_for(db, budgets_router)

    response = client.post("/budgets/", data={"category_id": str(category.id), "monthly_amount": bad})
    assert response.status_code == 400
    assert await count(db, Budget) == 0

    db.add(Budget(category_id=category.id, monthly_amount=Decimal("300.00")))
    await db.commit()
    budget = await db.scalar(select(Budget))
    response = client.post(f"/budgets/{budget.id}/update", data={"monthly_amount": bad})
    assert response.status_code == 400
    await db.refresh(budget)
    assert budget.monthly_amount == Decimal("300.00")


async def test_budget_accepts_formatted_amounts(db):
    category = Category(name="Groceries")
    db.add(category)
    await db.commit()
    client = client_for(db, budgets_router)
    response = client.post("/budgets/", data={"category_id": str(category.id), "monthly_amount": "$1,250.50"})
    assert response.status_code == 200
    assert (await db.scalar(select(Budget))).monthly_amount == Decimal("1250.50")


# ------------------------------------------------------------------ forecast

async def forecast_account(db):
    account = Account(name="Checking", account_type=AccountType.CHECKING, is_asset=True,
                      is_active=True, is_liquid=True)
    db.add(account)
    await db.commit()
    return account


def event_form(account, amount):
    return {"name": "Rent", "amount": amount, "frequency": "monthly",
            "next_date": "2027-01-01", "account_id": str(account.id)}


@pytest.mark.parametrize("bad", BAD_NUMBERS + ["0"])
async def test_forecast_event_rejects_bad_amounts(db, bad):
    account = await forecast_account(db)
    client = client_for(db, forecast_router)
    response = client.post("/forecast/events", data=event_form(account, bad), follow_redirects=False)
    assert response.status_code < 500
    assert await count(db, RecurringCashFlow) == 0


async def test_forecast_event_accepts_formatted_amount(db):
    account = await forecast_account(db)
    client = client_for(db, forecast_router)
    response = client.post("/forecast/events", data=event_form(account, "-1,450.00"), follow_redirects=False)
    assert response.status_code < 400
    event = await db.scalar(select(RecurringCashFlow))
    assert event.amount == Decimal("-1450.00")


# ------------------------------------------------------------------ net-worth CSV import

@pytest.mark.parametrize("raw", ["NaN", "Infinity", "-Infinity", "sNaN", "1e12", "abc", "", None])
def test_import_amount_rejects_unusable_values(raw):
    assert _parse_amount(raw) is None


@pytest.mark.parametrize("raw, expected", [
    ("1234.5", Decimal("1234.50")),
    ("$1,234.56", Decimal("1234.56")),
    ("(1,234.56)", Decimal("-1234.56")),
    ("-50", Decimal("-50.00")),
])
def test_import_amount_parses_real_values(raw, expected):
    assert _parse_amount(raw) == expected


async def test_import_never_stores_nan(db):
    client = client_for(db, settings_router)
    csv_text = (
        "date,total assets,total liabilities,net worth\n"
        "2026-01-01,NaN,1000,NaN\n"        # only one usable value: skipped
        "2026-02-01,Infinity,1000,5000\n"  # bad assets derived from the other two
        "2026-03-01,7000,1000,6000\n"
    )
    response = client.post("/settings/import-history",
                           files={"file": ("history.csv", csv_text.encode(), "text/csv")})
    assert response.status_code == 200
    rows = (await db.scalars(select(NetWorthHistory).order_by(NetWorthHistory.date))).all()
    assert [(r.date, r.total_assets, r.net_worth) for r in rows] == [
        (date(2026, 2, 1), Decimal("6000.00"), Decimal("5000.00")),
        (date(2026, 3, 1), Decimal("7000.00"), Decimal("6000.00")),
    ]
    assert all(r.total_assets.is_finite() and r.net_worth.is_finite() for r in rows)



async def test_import_tolerates_trailing_commas(db):
    """B-3: rows with more cells than headers used to crash the import with a 500."""
    client = client_for(db, settings_router)
    csv_text = (
        "date,total assets,total liabilities,net worth\n"
        "2026-01-01,7000,1000,6000,,\n"
        "2026-02-01,8000,1000,7000,extra,\n"
        ",,,,,\n"
    )
    response = client.post("/settings/import-history",
                           files={"file": ("history.csv", csv_text.encode(), "text/csv")})
    assert response.status_code == 200, response.text
    rows = (await db.scalars(select(NetWorthHistory).order_by(NetWorthHistory.date))).all()
    assert [(r.date, r.net_worth) for r in rows] == [
        (date(2026, 1, 1), Decimal("6000.00")),
        (date(2026, 2, 1), Decimal("7000.00")),
    ]


@pytest.mark.parametrize("content_length", ["abc", "", "1e3", "-"])
async def test_import_ignores_unparseable_content_length(db, content_length):
    """B-22: a non-numeric Content-Length used to raise in int()."""
    from app.routers.settings import import_history

    class FakeRequest:
        headers = {"content-length": content_length}

    class FakeUpload:
        filename = "history.csv"

        async def read(self, size=-1):
            return b"date,net worth\n2026-01-01,6000\n"

    response = await import_history(FakeRequest(), db, FakeUpload())
    assert response.status_code == 200
    assert "too large" not in response.body.decode()


async def test_import_rejects_oversized_body_without_content_length(db):
    """The size limit holds even when Content-Length is missing or unusable."""
    from app.routers import settings as settings_module

    class FakeRequest:
        headers = {}

    class FakeUpload:
        filename = "history.csv"

        async def read(self, size=-1):
            return b"x" * (settings_module.MAX_IMPORT_FILE_SIZE + 1)

    response = await settings_module.import_history(FakeRequest(), db, FakeUpload())
    assert "too large" in response.body.decode()
    assert (await db.scalar(select(func.count()).select_from(NetWorthHistory))) == 0

# ------------------------------------------------------------------ plan settings

def plan_form(**overrides):
    form = {
        "name": "Plan", "projection_years": "10",
        "cash_return_rate": "4", "taxable_return_rate": "7", "retirement_return_rate": "7",
        "real_estate_return_rate": "3", "liability_interest_rate": "5",
        "monthly_cash_contribution": "100", "monthly_taxable_contribution": "0",
        "monthly_retirement_contribution": "0", "monthly_employer_match": "0",
        "monthly_real_estate_contribution": "0", "monthly_liability_payment": "0",
    }
    form.update(overrides)
    return form


@pytest.mark.parametrize("field, value", [
    ("projection_years", "9000"),      # P0-3: used to be saved and break /plan for good
    ("projection_years", "0"),
    ("projection_years", "ten"),
    ("projection_years", "1.5"),
    ("cash_return_rate", "Infinity"),
    ("cash_return_rate", "NaN"),
    ("cash_return_rate", "1000"),      # Numeric(5, 2) overflow
    ("cash_return_rate", "-101"),
    ("monthly_cash_contribution", "Infinity"),
    ("monthly_cash_contribution", "NaN"),
    ("monthly_cash_contribution", "1e20"),
    ("monthly_cash_contribution", "-1"),
])
async def test_plan_rejects_bad_values_without_partial_update(db, field, value):
    service = PlanningService(db)
    settings = PlanSettings(name="Original", projection_years=10)
    db.add(settings)
    await db.commit()

    with pytest.raises(ValueError):
        await service.update_plan_settings(settings, plan_form(**{field: value}))

    await db.rollback()
    stored = await db.scalar(select(PlanSettings))
    assert stored.name == "Original" and stored.projection_years == 10
    assert stored.cash_return_rate == Decimal("4.00")
    # Nothing was assigned in memory either, so the error page projects sane values.
    assert settings.projection_years == 10 and settings.name == "Original"


async def test_plan_accepts_valid_values(db):
    service = PlanningService(db)
    settings = PlanSettings(name="Original")
    db.add(settings)
    await db.commit()
    await service.update_plan_settings(settings, plan_form(
        projection_years=str(MAX_PROJECTION_YEARS), cash_return_rate="-100",
        monthly_cash_contribution="$1,500", monthly_taxable_contribution="",
    ))
    stored = await db.scalar(select(PlanSettings))
    assert stored.projection_years == MAX_PROJECTION_YEARS
    assert stored.cash_return_rate == Decimal("-100.00")
    assert stored.monthly_cash_contribution == Decimal("1500.00")
    assert stored.monthly_taxable_contribution == Decimal("0.00")


async def test_plan_page_survives_previously_saved_bad_years(db):
    # A row saved before validation existed: the page must still load, clamped.
    db.add(PlanSettings(name="Legacy", projection_years=9000))
    await db.commit()
    client = client_for(db, plan_router)
    response = client.get("/plan/")
    assert response.status_code == 200

    projection = await PlanningService(db).build_projection(await db.scalar(select(PlanSettings)))
    assert len(projection["yearly_rows"]) <= MAX_PROJECTION_YEARS + 1


async def test_plan_route_rejects_huge_years_with_400(db):
    db.add(PlanSettings(name="Plan", projection_years=10))
    await db.commit()
    client = client_for(db, plan_router)
    response = client.post("/plan/", data=plan_form(projection_years="9000"), follow_redirects=False)
    assert response.status_code == 400
    assert "between 1 and 50" in response.text
    assert client.get("/plan/").status_code == 200
