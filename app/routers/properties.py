import uuid
from decimal import Decimal
from datetime import date
from fastapi import APIRouter, Depends, Request, Form, Query
from fastapi.responses import HTMLResponse
from app.text import check_length
from app.links import clean_link
from app.ids import parse_uuid
from app.money import parse_decimal, parse_money
from app.template_utils import Jinja2Templates
from sqlalchemy import false, select, or_
from sqlalchemy.orm import selectinload
from sqlalchemy.ext.asyncio import AsyncSession
from app.database import get_db
from app.periods import month_nav, parse_period
from app.flash import flash
from app.models import (
    Property,
    Account,
    AccountType,
    Transaction,
    Category,
    PropertyTransaction,
)
from app.services.calculations import CalculationService
from app.services.property_valuation import PropertyValuationService

from app.services.rental_categories import list_rental_categories
from app.services.rental_reporting import (
    is_refund, lifetime_totals, performance, performance_from_totals, summarize,
)
from app.routers.rental_details import router as rental_router
from app.timeutils import local_today

router = APIRouter(prefix="/properties")


def _parse_property_numbers(
    purchase_price: str | None,
    current_value: str | None,
    ownership_percent: str | None,
) -> tuple[Decimal | None, Decimal | None, Decimal]:
    """Validate the numeric property fields; raises ValueError for the user."""
    parsed_purchase = parse_money(purchase_price, "Purchase price") if purchase_price else None
    parsed_value = parse_money(current_value, "Current value") if current_value else None
    for label, v in (("Purchase price", parsed_purchase), ("Current value", parsed_value)):
        if v is not None and v < 0:
            raise ValueError(f"{label} cannot be negative.")
    parsed_pct = (
        parse_decimal(ownership_percent, "Ownership %") if ownership_percent else Decimal("100")
    )
    if not (Decimal("0") < parsed_pct <= Decimal("100")):
        raise ValueError("Ownership % must be greater than 0 and at most 100.")
    return parsed_purchase, parsed_value, parsed_pct

router.include_router(rental_router)
templates = Jinja2Templates(directory="app/templates")


async def _parse_date_and_loan(
    db: AsyncSession, purchase_date: str | None, loan_account_id: str | None
) -> tuple[date | None, uuid.UUID | None]:
    """Validate the purchase date and loan account, or raise ValueError (ROADMAP B-4).

    A malformed date or loan ID used to raise outside any handler, and an unknown
    loan ID broke the foreign key on Postgres; each returned 500.
    """
    parsed_date = None
    if purchase_date and purchase_date.strip():
        try:
            parsed_date = date.fromisoformat(purchase_date.strip())
        except ValueError:
            raise ValueError("Purchase date must be a valid date.") from None
    loan_uuid = None
    if loan_account_id and loan_account_id.strip():
        try:
            loan_uuid = uuid.UUID(loan_account_id.strip())
        except ValueError:
            raise ValueError("Invalid loan account.") from None
        if await db.get(Account, loan_uuid) is None:
            raise ValueError("Invalid loan account.")
    return parsed_date, loan_uuid


def _rental_month(year, month, period, today):
    """``?period=YYYY-MM`` (the shared month navigator, UI-40) or the older
    ``?year=&month=``, which links and bookmarks still use; else this month."""
    if period:
        return parse_period(period, today)
    return year or today.year, month or today.month



def _check_property_text(name, address, city, state, zip_code) -> None:
    for value, column, label in (
        (name, Property.name, "Name"), (address, Property.address, "Address"),
        (city, Property.city, "City"), (state, Property.state, "State"),
        (zip_code, Property.zip_code, "ZIP code"),
    ):
        check_length(value, column, label)


@router.get("/", response_class=HTMLResponse)
async def properties_list(
    request: Request,
    year: int | None = Query(default=None, ge=1900, le=9999),
    month: int | None = Query(default=None, ge=1, le=12),
    period: str | None = Query(default=None),
    db: AsyncSession = Depends(get_db),
):
    today = local_today()
    year, month = _rental_month(year, month, period, today)
    service = PropertyValuationService(db)
    properties = await service.get_all_properties_with_equity()
    calc_service = CalculationService(db)
    cash_flow = await calc_service.get_real_estate_cash_flow(year, month)

    active_ids = {p["property"].id for p in properties}
    # PERF-5: only the selected year's rows (all the summaries need); the
    # lifetime return adds its two sums up in SQL.
    rows = (
        (
            await db.execute(
                select(PropertyTransaction)
                .join(Transaction, PropertyTransaction.transaction_id == Transaction.id)
                .where(PropertyTransaction.property_id.in_(list(active_ids)) if active_ids else false(),
                       Transaction.date >= date(year, 1, 1), Transaction.date <= date(year, 12, 31))
                .options(
                    selectinload(PropertyTransaction.transaction).selectinload(Transaction.category)
                )
            )
        )
        .scalars()
        .all()
    )
    lifetime = await lifetime_totals(db, active_ids, today)
    for item in properties:
        net, capex = lifetime.get(item["property"].id, (Decimal("0"), Decimal("0")))
        item["performance"] = performance_from_totals(
            net, capex,
            item["property"].initial_cash_invested,
            item["equity"] if item["loan_balance_known"] else None,
        )
    # Calculate totals (using ownership-adjusted values)
    total_value = sum(p["adjusted_value"] or Decimal("0") for p in properties)
    # C-11: a property with no value still owes its loan, as on the dashboard.
    for p in properties:
        p["counted_equity"] = (
            p["equity"] if p["equity"] is not None
            else (p["adjusted_value"] or Decimal("0")) - (p["loan_balance"] or Decimal("0"))
        )
    total_equity = sum((p["counted_equity"] for p in properties), Decimal("0"))
    total_loans = sum(p["loan_balance"] or Decimal("0") for p in properties)

    return templates.TemplateResponse(
        "properties/index.html",
        {
            "request": request,
            "properties": properties,
            "total_value": total_value,
            "total_equity": total_equity,
            "total_loans": total_loans,
            "cash_flow": cash_flow,
            "cash_flow_month_label": date(year, month, 1).strftime("%B %Y"),
            "year": year,
            "nav": month_nav(year, month, "/properties/", today=today),
            "month": month,
            "monthly": summarize(rows, year, month),
            "annual": summarize(rows, year),
        },
    )


@router.get("/new", response_class=HTMLResponse)
async def new_property_form(
    request: Request,
    db: AsyncSession = Depends(get_db),
):
    # Get loan accounts for linking
    result = await db.execute(
        select(Account)
        .where(Account.account_type == AccountType.LOAN)
        .where(Account.is_active == True)
        .order_by(Account.name)
    )
    loan_accounts = result.scalars().all()

    return templates.TemplateResponse(
        "properties/form.html",
        {
            "request": request,
            "property": None,
            "loan_accounts": loan_accounts,
        },
    )


@router.post("/", response_class=HTMLResponse)
async def create_property(
    request: Request,
    db: AsyncSession = Depends(get_db),
    name: str = Form(...),
    address: str = Form(...),
    city: str = Form(...),
    state: str = Form(...),
    zip_code: str = Form(...),
    purchase_date: str = Form(None),
    purchase_price: str = Form(None),
    current_value: str = Form(None),
    zillow_url: str = Form(None),
    loan_account_id: str = Form(None),
    ownership_percent: str = Form("100"),
    initial_cash_invested: Decimal | None = Form(
        None, ge=0, max_digits=14, decimal_places=2
    ),
):
    try:
        parsed_purchase, parsed_value, parsed_pct = _parse_property_numbers(
            purchase_price, current_value, ownership_percent
        )
        parsed_purchase_date, loan_uuid = await _parse_date_and_loan(db, purchase_date, loan_account_id)
        parsed_zillow_url = clean_link(zillow_url, "Listing URL")
        _check_property_text(name, address, city, state, zip_code)
    except ValueError as exc:
        return HTMLResponse(str(exc), status_code=400)

    prop = Property(
        initial_cash_invested=initial_cash_invested,
        name=name,
        address=address,
        city=city,
        state=state,
        zip_code=zip_code,
        purchase_date=parsed_purchase_date,
        purchase_price=parsed_purchase,
        current_value=parsed_value,
        zillow_url=parsed_zillow_url,
        loan_account_id=loan_uuid,
        ownership_percent=parsed_pct,
    )
    db.add(prop)
    await db.commit()
    await db.refresh(prop)

    # Auto-fetch value from Zillow/Redfin if URL provided and no current value
    if parsed_zillow_url and not current_value:
        service = PropertyValuationService(db)
        await service.update_property_value(str(prop.id))

    return HTMLResponse(
        headers={"HX-Redirect": "/properties"},
        content="",
    )


@router.get("/{property_id}", response_class=HTMLResponse)
async def property_detail(
    request: Request,
    property_id: str,
    year: int | None = Query(default=None, ge=1900, le=9999),
    month: int | None = Query(default=None, ge=1, le=12),
    search: str = Query(default="", max_length=100),
    period: str | None = Query(default=None),
    db: AsyncSession = Depends(get_db),
):
    year, month = _rental_month(year, month, period, local_today())
    service = PropertyValuationService(db)
    data = await service.get_property_with_equity(str(parse_uuid(property_id)))

    if not data:
        return HTMLResponse("Property not found", status_code=404)

    rows = (
        (
            await db.execute(
                select(PropertyTransaction)
                .where(PropertyTransaction.property_id == parse_uuid(property_id))
                .options(
                    selectinload(PropertyTransaction.transaction).selectinload(Transaction.category),
                    selectinload(PropertyTransaction.receipts),
                )
            )
        )
        .scalars()
        .all()
    )
    start = date(year, month, 1)
    # Avoid overflowing year 9999 when constructing the next month.
    from calendar import monthrange

    end = date(year, month, monthrange(year, month)[1])
    candidates_query = (
        select(Transaction)
        .outerjoin(Category)
        .where(
            Transaction.date >= start,
            Transaction.date <= end,
            Transaction.is_hidden == False,
            Transaction.is_transfer == False,
            ~Transaction.id.in_(select(PropertyTransaction.transaction_id)),
        )
    )
    if search:
        candidates_query = candidates_query.where(
            Transaction.description.icontains(search, autoescape=True)
        )
    else:
        candidates_query = candidates_query.where(
            or_(
                Category.include_in_real_estate_income == True,
                Category.include_in_real_estate_expense == True,
            )
        )
    candidates = (
        (
            await db.execute(
                candidates_query.order_by(
                    Transaction.date.desc(), Transaction.id
                ).limit(101)
            )
        )
        .scalars()
        .all()
    )
    # Get value history
    from app.models import PropertyValueHistory

    history_result = await db.execute(
        select(PropertyValueHistory)
        .where(PropertyValueHistory.property_id == parse_uuid(property_id))
        .order_by(PropertyValueHistory.date.desc(), PropertyValueHistory.created_at.desc())
        .limit(500)
    )
    # The last 24 days with a value, one point each: the latest of the day
    # (older releases stored a row per refresh, UI-30).
    by_day = {}
    for point in history_result.scalars():
        by_day.setdefault(point.date, point)
        if len(by_day) == 24:
            break
    value_history = sorted(by_day.values(), key=lambda point: point.date)

    return templates.TemplateResponse(
        "properties/detail.html",
        {
            "request": request,
            "property": data["property"],
            "loan_balance": data["loan_balance"],
            "equity": data["equity"],
            "value_history": value_history,
            "adjusted_value": data["adjusted_value"],
            "full_value": data["full_value"],
            "full_loan": data["full_loan"],
            "year": year,
            "nav": month_nav(year, month, f"/properties/{data['property'].id}", keep={"search": search}),
            "month": month,
            "search": search,
            "monthly": summarize(rows, year, month),
            "annual": summarize(rows, year),
            "performance": performance(
                rows,
                data["property"].initial_cash_invested,
                data["equity"] if data["loan_balance_known"] else None,
            ),
            "rental_rows": sorted(
                [r for r in rows if start <= r.transaction.date <= end],
                key=lambda r: r.transaction.date,
                reverse=True,
            ),
            "candidates": candidates[:100],
            "more_candidates": len(candidates) > 100,
            "expense_categories": [c.name for c in await list_rental_categories(db)],
            "is_refund": is_refund,
        },
    )


@router.get("/{property_id}/edit", response_class=HTMLResponse)
async def edit_property_form(
    request: Request,
    property_id: str,
    db: AsyncSession = Depends(get_db),
):
    result = await db.execute(
        select(Property).where(Property.id == parse_uuid(property_id))
    )
    prop = result.scalar_one_or_none()

    if not prop:
        return HTMLResponse("Property not found", status_code=404)

    # Get loan accounts
    loan_result = await db.execute(
        select(Account)
        .where(Account.account_type == AccountType.LOAN)
        .where(Account.is_active == True)
        .order_by(Account.name)
    )
    loan_accounts = loan_result.scalars().all()

    return templates.TemplateResponse(
        "properties/form.html",
        {
            "request": request,
            "property": prop,
            "loan_accounts": loan_accounts,
        },
    )


@router.put("/{property_id}", response_class=HTMLResponse)
async def update_property(
    request: Request,
    property_id: str,
    db: AsyncSession = Depends(get_db),
    name: str = Form(...),
    address: str = Form(...),
    city: str = Form(...),
    state: str = Form(...),
    zip_code: str = Form(...),
    purchase_date: str = Form(None),
    purchase_price: str = Form(None),
    current_value: str = Form(None),
    zillow_url: str = Form(None),
    loan_account_id: str = Form(None),
    ownership_percent: str = Form("100"),
    initial_cash_invested: Decimal | None = Form(
        None, ge=0, max_digits=14, decimal_places=2
    ),
):
    result = await db.execute(
        select(Property).where(Property.id == parse_uuid(property_id))
    )
    prop = result.scalar_one_or_none()

    if not prop:
        return HTMLResponse("Property not found", status_code=404)

    try:
        parsed_purchase, parsed_value, parsed_pct = _parse_property_numbers(
            purchase_price, current_value, ownership_percent
        )
        parsed_purchase_date, loan_uuid = await _parse_date_and_loan(db, purchase_date, loan_account_id)
        parsed_zillow_url = clean_link(zillow_url, "Listing URL")
        _check_property_text(name, address, city, state, zip_code)
    except ValueError as exc:
        return HTMLResponse(str(exc), status_code=400)

    # Check if URL is being added or changed
    url_changed = parsed_zillow_url and parsed_zillow_url != prop.zillow_url

    prop.initial_cash_invested = initial_cash_invested
    prop.name = name
    prop.address = address
    prop.city = city
    prop.state = state
    prop.zip_code = zip_code
    prop.purchase_date = parsed_purchase_date
    prop.purchase_price = parsed_purchase
    prop.current_value = parsed_value
    prop.zillow_url = parsed_zillow_url
    prop.loan_account_id = loan_uuid
    prop.ownership_percent = parsed_pct

    await db.commit()

    # Auto-fetch value from Zillow/Redfin if URL added/changed and no current value provided
    if url_changed and not current_value:
        service = PropertyValuationService(db)
        await service.update_property_value(property_id)

    return HTMLResponse(
        headers={"HX-Redirect": "/properties"},
        content="",
    )


@router.post("/{property_id}/refresh-value", response_class=HTMLResponse)
async def refresh_property_value(
    request: Request,
    property_id: str,
    db: AsyncSession = Depends(get_db),
):
    service = PropertyValuationService(db)
    result = await service.refresh_value_from_url(str(parse_uuid(property_id)))

    # Report what actually happened. Checking prop.current_value here reported
    # "updated" whenever the property already had a value, even if the fetch was
    # blocked or rejected and nothing changed (ROADMAP B-7).
    if result.updated:
        return _value_updated(request, result.property)
    return templates.TemplateResponse(
        "properties/partials/value_error.html",
        {"request": request, "error": result.error, "property": result.property},
    )


@router.post("/{property_id}/update-value", response_class=HTMLResponse)
async def update_property_value_manual(
    request: Request,
    property_id: str,
    db: AsyncSession = Depends(get_db),
    value: str = Form(...),
):
    try:
        parsed_value = parse_money(value, "Value")
        if parsed_value < 0:
            raise ValueError("Value cannot be negative.")
    except ValueError as exc:
        return templates.TemplateResponse(
            "properties/partials/value_error.html",
            {"request": request, "error": str(exc)},
        )

    service = PropertyValuationService(db)
    prop = await service.update_property_value(
        property_id,
        value=parsed_value,
        source="manual",
    )

    if not prop:
        return templates.TemplateResponse(
            "properties/partials/value_error.html",
            {"request": request, "error": "Property not found"},
        )

    return _value_updated(request, prop)


def _value_updated(request: Request, prop):
    """A new value changes the stats, equity and the value chart above the form,
    which a status-only swap left stale (UI-25): reload the page."""
    response = templates.TemplateResponse(
        "properties/partials/value_updated.html",
        {"request": request, "property": prop},
    )
    response.headers["HX-Refresh"] = "true"
    flash(request, "Property value updated.")
    return response


@router.delete("/{property_id}", response_class=HTMLResponse)
async def delete_property(
    request: Request,
    property_id: str,
    db: AsyncSession = Depends(get_db),
):
    result = await db.execute(
        select(Property).where(Property.id == parse_uuid(property_id))
    )
    prop = result.scalar_one_or_none()

    if prop:
        await db.delete(prop)
        await db.commit()

    return HTMLResponse(
        headers={"HX-Redirect": "/properties"},
        content="",
    )
