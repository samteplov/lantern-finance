import uuid
from datetime import date
from decimal import Decimal
from io import BytesIO
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import event, select, func
from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker
from app.database import Base, get_db
from app.models import (
    Account,
    AccountType,
    Property,
    Transaction,
    PropertyReceipt,
)
from app.models.property_transaction import RentalExpenseCategory, PropertyTransaction
from app.services.rental_reporting import EXPENSE_CATEGORIES
from app.routers.properties import router
from app.routers.rental_details import read_pdf, MAX_RECEIPT_BYTES
from starlette.datastructures import UploadFile
from fastapi import HTTPException


@pytest.fixture
async def rental_db(tmp_path):
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path}/rental.db")

    @event.listens_for(engine.sync_engine, "connect")
    def foreign_keys(conn, _):
        conn.execute("PRAGMA foreign_keys=ON")

    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    async with async_sessionmaker(engine, expire_on_commit=False)() as db:
        db.add_all(
            [
                RentalExpenseCategory(
                    name=n,
                    normalized_name=n.casefold(),
                    is_capital_improvement=n == "Capital improvements",
                )
                for n in EXPENSE_CATEGORIES
            ]
        )
        account = Account(name="Checking", account_type=AccountType.CHECKING)
        prop = Property(
            name="Rental",
            address="1 Main",
            city="Town",
            state="NY",
            zip_code="10000",
            initial_cash_invested=Decimal(20000),
            current_value=Decimal(30000),
        )
        other = Property(
            name="Other", address="2 Main", city="Town", state="NY", zip_code="10000"
        )
        db.add_all([account, prop, other])
        await db.flush()
        tx = Transaction(
            account_id=account.id,
            date=date(2026, 1, 2),
            amount=-100,
            description="Repair <script>",
        )
        db.add(tx)
        await db.commit()
        yield db, prop, other, tx
    await engine.dispose()


def client_for(db):
    app = FastAPI()
    app.include_router(router)

    async def override():
        yield db

    app.dependency_overrides[get_db] = override
    return TestClient(app)


async def test_assignment_receipt_roundtrip_scope_and_cascades(rental_db):
    db, prop, other, tx = rental_db
    client = client_for(db)
    base = f"/properties/{prop.id}/transactions/{tx.id}"
    response = client.post(
        base, data={"expense_category": "Maintenance & repairs"}, follow_redirects=False
    )
    assert response.status_code == 303
    assert (
        client.post(
            f"/properties/{other.id}/transactions/{tx.id}", follow_redirects=False
        ).status_code
        == 409
    )
    pdf = b"%PDF-1.7\nreceipt\n%%EOF"
    response = client.post(
        base + "/receipts",
        files={"receipt": ("../receipt.pdf", pdf, "application/pdf")},
        follow_redirects=False,
    )
    assert response.status_code == 303
    receipt = (await db.execute(select(PropertyReceipt))).scalar_one()
    assert receipt.filename == "receipt.pdf"
    download = client.get(f"/properties/{prop.id}/receipts/{receipt.id}")
    assert download.content == pdf
    assert download.headers["content-disposition"].startswith("attachment;")
    assert (
        client.get(f"/properties/{other.id}/receipts/{receipt.id}").status_code == 404
    )
    assert (
        client.post(f"/properties/{other.id}/receipts/{receipt.id}/delete").status_code
        == 404
    )
    page = client.get(f"/properties/{prop.id}?year=2026&month=1")
    assert page.status_code == 200
    assert "Repair &lt;script&gt;" in page.text
    assert "receipt.pdf" in page.text
    assert client.get("/properties/?year=2026&month=1").status_code == 200
    assert client.post(base + "/remove", follow_redirects=False).status_code == 303
    assert await db.scalar(select(func.count()).select_from(PropertyReceipt)) == 0
    assert await db.get(Transaction, tx.id) is not None


async def test_invalid_inputs_and_missing_resources(rental_db):
    db, prop, other, tx = rental_db
    client = client_for(db)
    base = f"/properties/{prop.id}/transactions/{tx.id}"
    assert client.post(base, data={"expense_category": "unknown"}).status_code == 422
    assert (
        client.post(f"/properties/{prop.id}/transactions/{uuid.uuid4()}").status_code
        == 404
    )
    assert client.get(f"/properties/{prop.id}?month=13").status_code == 422
    assert (
        client.post(
            base + "/receipts", files={"receipt": ("x.pdf", b"bad")}
        ).status_code
        == 404
    )
    tx.is_transfer = True
    await db.commit()
    assert client.post(base).status_code == 422


async def test_pdf_validation():
    for data, status in [(b"not PDF", 422), (b"%PDF-" + b"x" * MAX_RECEIPT_BYTES, 413)]:
        with pytest.raises(HTTPException) as error:
            await read_pdf(UploadFile(BytesIO(data), filename="receipt.pdf"))
        assert error.value.status_code == status


async def test_investment_form_and_search(rental_db):
    db, prop, other, tx = rental_db
    client = client_for(db)
    form = dict(
        name=prop.name,
        address=prop.address,
        city=prop.city,
        state=prop.state,
        zip_code=prop.zip_code,
        initial_cash_invested="-1",
    )
    assert client.put(f"/properties/{prop.id}", data=form).status_code == 422
    form["initial_cash_invested"] = "1234.56"
    assert client.put(f"/properties/{prop.id}", data=form).status_code == 200
    await db.refresh(prop)
    assert prop.initial_cash_invested == Decimal("1234.56")
    page = client.get(f"/properties/{prop.id}?year=2026&month=1&search=Repair")
    assert page.status_code == 200
    assert "Repair &lt;script&gt;" in page.text
    form["initial_cash_invested"] = ""
    assert client.put(f"/properties/{prop.id}", data=form).status_code == 200
    await db.refresh(prop)
    assert prop.initial_cash_invested is None


async def test_missing_loan_balance_disables_return(rental_db):
    from app.services.property_valuation import PropertyValuationService

    db, prop, other, tx = rental_db
    loan = Account(name="Mortgage", account_type=AccountType.LOAN)
    db.add(loan)
    await db.flush()
    prop.loan_account_id = loan.id
    await db.commit()
    data = await PropertyValuationService(db).get_property_with_equity(str(prop.id))
    assert data["loan_balance_known"] is False
    client = client_for(db)
    page = client.get(f"/properties/{prop.id}")
    assert page.status_code == 200
    assert "Unavailable" in page.text


def test_migration_upgrade_downgrade():
    import importlib.util
    from sqlalchemy import create_engine, inspect
    from alembic.migration import MigrationContext
    from alembic.operations import Operations

    spec = importlib.util.spec_from_file_location(
        "rental_migration", "alembic/versions/025_property_rental_details.py"
    )
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)
    engine = create_engine("sqlite://")
    with engine.begin() as conn:
        conn.exec_driver_sql("CREATE TABLE properties (id UUID PRIMARY KEY)")
        conn.exec_driver_sql("CREATE TABLE transactions (id UUID PRIMARY KEY)")
        with Operations.context(MigrationContext.configure(conn)):
            migration.upgrade()
            assert "property_receipts" in inspect(conn).get_table_names()
            assert "initial_cash_invested" in {
                c["name"] for c in inspect(conn).get_columns("properties")
            }
            migration.downgrade()
            assert "property_receipts" not in inspect(conn).get_table_names()
            assert "initial_cash_invested" not in {
                c["name"] for c in inspect(conn).get_columns("properties")
            }
    engine.dispose()


async def test_custom_category_assignment_removal_preserves_receipts(rental_db):
    db, prop, other, tx = rental_db
    client = client_for(db)
    url = "/properties/rental-categories"
    assert client.get(url).status_code == 200
    assert (
        client.post(
            url,
            data={"name": "  New   roof ", "is_capital_improvement": "true"},
            follow_redirects=False,
        ).status_code
        == 303
    )
    assert client.post(url, data={"name": "NEW ROOF"}).status_code == 409
    assert client.post(url, data={"name": "   "}).status_code == 422
    assert client.post(url, data={"name": "x" * 101}).status_code == 422
    # Rollbacks expire fixture objects; keep IDs independently for subsequent requests.
    await db.refresh(prop)
    await db.refresh(tx)
    prop_id, tx_id = prop.id, tx.id
    base = f"/properties/{prop_id}/transactions/{tx_id}"
    assert (
        client.post(
            base, data={"expense_category": "New roof"}, follow_redirects=False
        ).status_code
        == 303
    )
    assert (
        client.post(
            base + "/receipts",
            files={"receipt": ("roof.pdf", b"%PDF-1.7\n%%EOF")},
            follow_redirects=False,
        ).status_code
        == 303
    )
    row = await db.get(PropertyTransaction, tx_id)
    assert row.rental_category.is_capital_improvement
    from app.services.rental_reporting import performance

    assert performance([row], Decimal(20000), Decimal(30000))["basis"] == 20100
    assert "New roof" in client.get(f"/properties/{prop_id}?year=2026&month=1").text
    assert (
        client.post(
            url + "/delete", data={"name": "New roof", "replacement": "New roof"}
        ).status_code
        == 422
    )
    assert (
        client.post(
            url + "/delete", data={"name": "New roof", "replacement": "missing"}
        ).status_code
        == 422
    )
    assert client.post(url + "/delete", data={"name": "Other"}).status_code == 422
    assert (
        client.post(
            url + "/delete",
            data={"name": "New roof", "replacement": "Capital improvements"},
            follow_redirects=False,
        ).status_code
        == 303
    )
    await db.refresh(row)
    assert row.expense_category == "Capital improvements"
    assert await db.scalar(select(func.count()).select_from(PropertyReceipt)) == 1
    assert client.post(base, data={"expense_category": "New roof"}).status_code == 422
    assert await db.get(RentalExpenseCategory, "New roof") is None
    # Built-in categories can also be removed.
    assert (
        client.post(
            url + "/delete",
            data={"name": "Capital improvements", "replacement": "Other"},
            follow_redirects=False,
        ).status_code
        == 303
    )
    await db.refresh(row)
    assert row.expense_category == "Other"
    assert performance([row], Decimal(20000), Decimal(30000))["basis"] == 20000


def test_category_migration_preserves_existing_assignments():
    import importlib.util
    from sqlalchemy import create_engine, inspect
    from alembic.migration import MigrationContext
    from alembic.operations import Operations

    engine = create_engine("sqlite://")
    with engine.begin() as conn:
        conn.exec_driver_sql("CREATE TABLE properties (id UUID PRIMARY KEY)")
        conn.exec_driver_sql("CREATE TABLE transactions (id UUID PRIMARY KEY)")
        with Operations.context(MigrationContext.configure(conn)):
            migrations = []
            for path in [
                "025_property_rental_details",
                "026_rental_expense_categories",
            ]:
                spec = importlib.util.spec_from_file_location(
                    path, f"alembic/versions/{path}.py"
                )
                module = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(module)
                migrations.append(module)
            migrations[0].upgrade()
            conn.exec_driver_sql(
                "INSERT INTO property_transactions VALUES ('a', 'b', 'Capital improvements')"
            )
            migrations[1].upgrade()
            assert (
                conn.exec_driver_sql(
                    "SELECT expense_category FROM property_transactions"
                ).scalar_one()
                == "Capital improvements"
            )
            assert (
                conn.exec_driver_sql(
                    "SELECT count(*) FROM rental_expense_categories"
                ).scalar_one()
                == 9
            )
            assert inspect(conn).get_foreign_keys("property_transactions")[-1]
            migrations[1].downgrade()
            assert (
                conn.exec_driver_sql(
                    "SELECT count(*) FROM property_transactions"
                ).scalar_one()
                == 1
            )
    engine.dispose()


async def test_c21_refund_row_gets_a_category_picker_and_nets_expenses(rental_db):
    """C-21 (approved 12-27): a refund on a repair category is shown with the
    rental-category picker, nets its bucket, and isn't counted as income."""
    from app.models import Category

    db, prop, other, tx = rental_db
    repairs = Category(name="Rental repairs", include_in_real_estate_expense=True)
    db.add(repairs)
    await db.flush()
    tx.category_id = repairs.id
    refund = Transaction(account_id=tx.account_id, date=date(2026, 1, 9), amount=Decimal(40),
                         description="Repair refund", category_id=repairs.id)
    db.add(refund)
    await db.commit()
    client = client_for(db)
    for t in (tx, refund):
        assert client.post(f"/properties/{prop.id}/transactions/{t.id}",
                           data={"expense_category": "Maintenance & repairs"},
                           follow_redirects=False).status_code == 303
    page = client.get(f"/properties/{prop.id}?year=2026&month=1").text
    refund_row = next(r for r in page.split("<tr") if "Repair refund" in r)
    assert "expense_category" in refund_row and "Refund" in refund_row
    assert "Rental income" not in refund_row
    stored = await db.get(PropertyTransaction, refund.id)
    assert stored.expense_category == "Maintenance & repairs"
