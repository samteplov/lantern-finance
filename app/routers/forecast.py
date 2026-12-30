from datetime import date
from decimal import Decimal, InvalidOperation

from app.money import parse_money
import uuid
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, Form, Query, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.flash import flash
from app.ids import parse_uuid
from app.models import Account, RecurringCashFlow, Transaction
from app.services.forecast import FREQUENCIES, ForecastService
from app.template_utils import Jinja2Templates

router = APIRouter(prefix="/forecast")
templates = Jinja2Templates(directory="app/templates")


def _uuid_or_none(value: str | None) -> uuid.UUID | None:
    try:
        return uuid.UUID(value) if value else None
    except (TypeError, ValueError):
        return None


# The horizons the page offers (UI-43); anything else falls back to 90.
HORIZONS = (30, 60, 90, 180)
DEFAULT_HORIZON = 90


def _horizon(value) -> int:
    try:
        days = int(value)
    except (TypeError, ValueError):
        return DEFAULT_HORIZON
    return days if days in HORIZONS else DEFAULT_HORIZON


def _forecast_redirect(account_id: uuid.UUID | None, days=None) -> RedirectResponse:
    params = {}
    if account_id:
        params["account_id"] = str(account_id)
    if _horizon(days) != DEFAULT_HORIZON:
        params["days"] = _horizon(days)
    suffix = "?" + urlencode(params) if params else ""
    return RedirectResponse(url=f"/forecast{suffix}", status_code=303)


EVENT_ERRORS = {
    "Enter a name and a non-zero amount.",
    "Choose a valid frequency.",
    "Choose an active liquid asset account.",
}


async def _validated_event(db, name, amount, frequency, next_date, account_id):
    """The checked values of an event form, or ValueError (create and edit)."""
    parsed_amount = parse_money(amount, "Amount")  # rejects NaN/Infinity and oversize values
    parsed_date = date.fromisoformat(next_date)
    account = await db.get(Account, uuid.UUID(account_id))
    if not name.strip() or not parsed_amount.is_finite() or parsed_amount == 0:
        raise ValueError("Enter a name and a non-zero amount.")
    if frequency not in FREQUENCIES:
        raise ValueError("Choose a valid frequency.")
    if account is None or not account.is_active or not account.is_asset or not account.is_liquid:
        raise ValueError("Choose an active liquid asset account.")
    return name.strip()[:150], parsed_amount, frequency, parsed_date, account


async def _page_data(
    request: Request,
    db: AsyncSession,
    error: str | None = None,
    selected_account_id: uuid.UUID | None = None,
    days: int = DEFAULT_HORIZON,
    form: dict | None = None,
) -> dict:
    service = ForecastService(db)
    accounts_result = await db.execute(
        select(Account)
        .where(Account.is_active.is_(True), Account.is_asset.is_(True), Account.is_liquid.is_(True))
        .order_by(Account.name)
    )
    accounts = list(accounts_result.scalars())
    if selected_account_id and selected_account_id not in {account.id for account in accounts}:
        selected_account_id = None
    forecast = await service.get_forecast(days=days, account_id=selected_account_id)
    return {
        "request": request,
        "forecast": forecast,
        "events": await service.get_active_events(selected_account_id),
        "transactions": await service.get_transaction_candidates(),
        "accounts": accounts,
        "selected_account_id": str(selected_account_id) if selected_account_id else "",
        "frequencies": FREQUENCIES,
        "error": error,
        "horizons": HORIZONS,
        "days": days,
        "form": form or {},   # the add form as typed, after a refused save
    }


@router.get("", response_class=HTMLResponse)
async def forecast_page(
    request: Request,
    db: AsyncSession = Depends(get_db),
    account_id: str | None = Query(None),
    days: str | None = Query(None),
):
    try:
        selected_account_id = uuid.UUID(account_id) if account_id else None
    except ValueError:
        selected_account_id = None
    return templates.TemplateResponse(
        "forecast/index.html",
        await _page_data(request, db, selected_account_id=selected_account_id, days=_horizon(days)),
    )


@router.post("/events", response_class=HTMLResponse)
async def create_event(
    request: Request,
    db: AsyncSession = Depends(get_db),
    name: str = Form(...),
    amount: str = Form(...),
    frequency: str = Form(...),
    next_date: str = Form(...),
    account_id: str = Form(...),
    forecast_account_id: str | None = Form(None),
    forecast_days: str | None = Form(None),
):
    try:
        name, parsed_amount, frequency, parsed_date, account = await _validated_event(
            db, name, amount, frequency, next_date, account_id)
    except (InvalidOperation, TypeError, ValueError) as exc:
        # Say what was wrong, and keep what was typed (the page used to come back
        # with a generic message and an empty form).
        message = str(exc) if str(exc) in EVENT_ERRORS else "Enter valid event details and choose a liquid asset account."
        form = {"name": name, "amount": amount, "frequency": frequency, "next_date": next_date,
                "account_id": account_id}
        return templates.TemplateResponse(
            "forecast/index.html",
            await _page_data(
                request,
                db,
                message,
                _uuid_or_none(forecast_account_id),
                _horizon(forecast_days),
                form=form,
            ),
            status_code=400,
        )

    db.add(
        RecurringCashFlow(
            account_id=account.id,
            name=name,
            amount=parsed_amount,
            frequency=frequency,
            next_date=parsed_date,
        )
    )
    await db.commit()
    flash(request, "Forecast event added.")
    return _forecast_redirect(_uuid_or_none(forecast_account_id), forecast_days)


@router.get("/events/{event_id}/edit", response_class=HTMLResponse)
async def edit_event_form(
    request: Request,
    event_id: str,
    db: AsyncSession = Depends(get_db),
    forecast_account_id: str | None = Query(None),
    days: str | None = Query(None),
):
    """Edit a scheduled event in place of delete-and-re-add (UI-43)."""
    event = await db.get(RecurringCashFlow, parse_uuid(event_id))
    if event is None:
        return HTMLResponse("Forecast event not found", status_code=404)
    return await _render_edit(request, db, event, forecast_account_id, days)


async def _render_edit(request, db, event, forecast_account_id, days, error=None, status_code=200, form=None):
    accounts = (await db.execute(
        select(Account)
        .where(Account.is_active.is_(True), Account.is_asset.is_(True), Account.is_liquid.is_(True))
        .order_by(Account.name)
    )).scalars().all()
    return templates.TemplateResponse(
        "forecast/edit_event.html",
        {"request": request, "event": event, "accounts": accounts, "frequencies": FREQUENCIES,
         "forecast_account_id": forecast_account_id or "", "days": _horizon(days), "error": error,
         "form": form or {},
         "event_account": await db.get(Account, event.account_id),
         "back_url": _forecast_redirect(_uuid_or_none(forecast_account_id), days).headers["location"]},
        status_code=status_code,
    )


@router.post("/events/{event_id}/update", response_class=HTMLResponse)
async def update_event(
    request: Request,
    event_id: str,
    db: AsyncSession = Depends(get_db),
    name: str = Form(...),
    amount: str = Form(...),
    frequency: str = Form(...),
    next_date: str = Form(...),
    account_id: str = Form(...),
    forecast_account_id: str | None = Form(None),
    forecast_days: str | None = Form(None),
):
    event = await db.get(RecurringCashFlow, parse_uuid(event_id))
    if event is None:
        return HTMLResponse("Forecast event not found", status_code=404)
    try:
        values = await _validated_event(db, name, amount, frequency, next_date, account_id)
    except (InvalidOperation, TypeError, ValueError) as exc:
        # Only the checks' own messages; parser errors get the generic text.
        message = str(exc) if str(exc) in EVENT_ERRORS else "Enter valid event details."
        form = {"name": name, "amount": amount, "frequency": frequency, "next_date": next_date,
                "account_id": account_id}
        return await _render_edit(request, db, event, forecast_account_id, forecast_days,
                                  error=message, status_code=400, form=form)
    event.name, event.amount, event.frequency, event.next_date, account = values
    event.account_id = account.id
    await db.commit()
    flash(request, "Forecast event updated.")
    return _forecast_redirect(_uuid_or_none(forecast_account_id), forecast_days)


@router.post("/events/from-transaction")
async def create_event_from_transaction(
    request: Request,
    db: AsyncSession = Depends(get_db),
    transaction_id: str = Form(...),
    frequency: str = Form(...),
    next_date: str = Form(...),
    forecast_account_id: str | None = Form(None),
    forecast_days: str | None = Form(None),
):
    try:
        transaction = await db.get(Transaction, uuid.UUID(transaction_id))
        parsed_date = date.fromisoformat(next_date)
        if transaction is None or transaction.is_hidden or transaction.is_transfer:
            raise ValueError
        account = await db.get(Account, transaction.account_id)
        if account is None or not account.is_active or not account.is_asset or not account.is_liquid:
            raise ValueError
        if frequency not in FREQUENCIES:
            raise ValueError
    except (TypeError, ValueError):
        # This used to redirect back with no message, so nothing seemed to happen.
        return templates.TemplateResponse(
            "forecast/index.html",
            await _page_data(
                request,
                db,
                "Choose a visible, non-transfer transaction from an active liquid account, a frequency and a start date.",
                _uuid_or_none(forecast_account_id),
                _horizon(forecast_days),
            ),
            status_code=400,
        )

    db.add(
        RecurringCashFlow(
            account_id=account.id,
            name=(transaction.clean_description or transaction.description).strip()[:150],
            amount=Decimal(transaction.amount).quantize(Decimal("0.01")),
            frequency=frequency,
            next_date=parsed_date,
        )
    )
    await db.commit()
    flash(request, "Forecast event added.")
    return _forecast_redirect(_uuid_or_none(forecast_account_id), forecast_days)


@router.post("/events/{event_id}/delete")
async def delete_event(
    request: Request,
    event_id: str,
    db: AsyncSession = Depends(get_db),
    forecast_account_id: str | None = Form(None),
    forecast_days: str | None = Form(None),
):
    try:
        event_uuid = uuid.UUID(event_id)
    except ValueError:
        event_uuid = None
    event = await db.get(RecurringCashFlow, event_uuid) if event_uuid else None
    if event:
        await db.delete(event)
        await db.commit()
        flash(request, "Forecast event deleted.")
    return _forecast_redirect(_uuid_or_none(forecast_account_id), forecast_days)
