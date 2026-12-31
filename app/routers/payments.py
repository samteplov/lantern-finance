import re
from calendar import monthcalendar, monthrange
from datetime import date, timedelta
from decimal import Decimal
from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import HTMLResponse
from app.template_utils import Jinja2Templates
from sqlalchemy import and_, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.ids import parse_uuid
from app.models import Account, AccountType, BalanceSnapshot, Category, Transaction
from app.services.sync import SyncService
from app.timeutils import local_today

router = APIRouter(prefix="/payments")
templates = Jinja2Templates(directory="app/templates")


def _date_for_day(year: int, month: int, day: int) -> date:
    last_day = monthrange(year, month)[1]
    return date(year, month, min(day, last_day))


def _next_due_date(today: date, due_day: int) -> date:
    this_month_due = _date_for_day(today.year, today.month, due_day)
    if this_month_due >= today:
        return this_month_due
    if today.month == 12:
        return _date_for_day(today.year + 1, 1, due_day)
    return _date_for_day(today.year, today.month + 1, due_day)


def _previous_month(year: int, month: int) -> tuple[int, int]:
    if month == 1:
        return year - 1, 12
    return year, month - 1


def _next_month(year: int, month: int) -> tuple[int, int]:
    if month == 12:
        return year + 1, 1
    return year, month + 1


def _statement_close_for_due(due_date: date, close_day: int) -> date:
    candidate = _date_for_day(due_date.year, due_date.month, close_day)
    if candidate < due_date:
        return candidate
    prev_year, prev_month = _previous_month(due_date.year, due_date.month)
    return _date_for_day(prev_year, prev_month, close_day)


def _previous_close(close_date: date, close_day: int) -> date:
    prev_year, prev_month = _previous_month(close_date.year, close_date.month)
    return _date_for_day(prev_year, prev_month, close_day)


def _due_impact_for_amount(account: Account, amount: Decimal) -> Decimal:
    # For statement-based liabilities, charges typically post negative and
    # credits/payments positive, so invert sign for due-impact normalization.
    if account.account_type in {AccountType.CREDIT_CARD, AccountType.LOAN}:
        return -amount
    # Fallback behavior for non-liability account types.
    return -amount if account.is_asset else amount


def _estimated_due_from_net(account: Account, net_amount: Decimal) -> Decimal:
    normalized = _due_impact_for_amount(account, net_amount)
    return normalized if normalized > 0 else Decimal("0")


# "BALANCE TRANSFER" (and "BAL XFER") on a card is a real charge, moved
# from another card, that the next statement bills; sync flags it as a
# transfer because of the word (C-10).
_BALANCE_TRANSFER_RE = re.compile(r"\bbal(?:ance)?\.?\s+(?:transfer|xfer)\b", re.IGNORECASE)


def _counts_toward_statement(account: Account, txn: Transaction, category_name: str | None) -> bool:
    """Does this row change what the statement will bill? (C-10)

    - A card payment never does: it pays the *previous* statement. It used to
      count whenever it wasn't flagged as a transfer (a user un-flagging it, or
      an issuer wording sync didn't catch), cutting the estimate by the whole
      last bill.
    - A balance transfer charge does, even though sync flags it a transfer.
    - Otherwise as before: transfers and "Transfer(s)" categories don't.
    """
    if SyncService._is_card_payment(txn.description or "", txn.amount, AccountType.CREDIT_CARD) \
            and account.account_type == AccountType.CREDIT_CARD:
        return False
    if txn.amount < 0 and _BALANCE_TRANSFER_RE.search(txn.description or ""):
        return True
    if txn.is_transfer:
        return False
    return (category_name or "").strip().lower() not in ("transfer", "transfers")


async def _statement_transactions(
    db: AsyncSession,
    account: Account,
    statement_start: date,
    statement_end: date,
) -> list[Transaction]:
    """The rows the due estimate counts, newest first."""
    result = await db.execute(
        select(Transaction, Category.name)
        .outerjoin(Category, Transaction.category_id == Category.id)
        .where(
            and_(
                Transaction.account_id == account.id,
                Transaction.date >= statement_start,
                Transaction.date <= statement_end,
                Transaction.is_hidden == False,
            )
        )
        .order_by(Transaction.date.desc(), Transaction.created_at.desc())
    )
    return [txn for txn, category_name in result.all()
            if _counts_toward_statement(account, txn, category_name)]


async def _statement_net_amount(
    db: AsyncSession,
    account: Account,
    statement_start: date,
    statement_end: date,
) -> Decimal:
    transactions = await _statement_transactions(db, account, statement_start, statement_end)
    return sum((txn.amount for txn in transactions), Decimal("0"))


async def _build_payment_row(
    db: AsyncSession,
    account: Account,
    latest_balance: Decimal | None,
    due_date: date,
    today: date,
    allow_partial_statement_estimate: bool,
) -> dict:
    statement_close_date = None
    statement_start = None
    statement_end = None
    amount_due = None
    amount_due_source = None

    if (
        account.fixed_monthly_payment is not None
        and account.account_type in {AccountType.LOAN, AccountType.REAL_ESTATE}
    ):
        amount_due = Decimal(account.fixed_monthly_payment)
        amount_due_source = "fixed"
    elif account.statement_close_day:
        statement_close_date = _statement_close_for_due(
            due_date,
            int(account.statement_close_day),
        )
        previous_close = _previous_close(statement_close_date, int(account.statement_close_day))
        statement_start = previous_close + timedelta(days=1)
        statement_end = statement_close_date

        # For calendar months in the future, avoid showing a misleading
        # estimate before the statement window has actually closed.
        if allow_partial_statement_estimate or statement_close_date <= today:
            net_amount = await _statement_net_amount(
                db,
                account,
                statement_start,
                statement_end,
            )
            amount_due = _estimated_due_from_net(account, net_amount)
            amount_due_source = "statement"
        else:
            amount_due_source = "statement_pending"

    days_until_due = (due_date - today).days
    return {
        "account_id": str(account.id),
        "account_name": account.name,
        "institution": account.institution,
        "payment_url": account.payment_url,
        "due_date": due_date,
        "days_until_due": days_until_due,
        "statement_close_date": statement_close_date,
        "statement_start": statement_start,
        "statement_end": statement_end,
        "amount_due": amount_due,
        "amount_due_source": amount_due_source,
        "latest_balance": latest_balance,
    }


@router.get("/", response_class=HTMLResponse)
async def payments_index(
    request: Request,
    db: AsyncSession = Depends(get_db),
    year: int | None = Query(None, ge=1900, le=9999),
    month: int | None = Query(None, ge=1, le=12),
):
    today = local_today()
    display_year = year or today.year
    display_month = month or today.month

    latest_balance_subq = (
        select(
            BalanceSnapshot.account_id,
            func.max(BalanceSnapshot.date).label("max_date"),
        )
        .group_by(BalanceSnapshot.account_id)
        .subquery()
    )

    accounts_result = await db.execute(
        select(Account, BalanceSnapshot.balance)
        .outerjoin(latest_balance_subq, Account.id == latest_balance_subq.c.account_id)
        .outerjoin(
            BalanceSnapshot,
            and_(
                BalanceSnapshot.account_id == latest_balance_subq.c.account_id,
                BalanceSnapshot.date == latest_balance_subq.c.max_date,
            ),
        )
        .where(
            and_(
                Account.is_active == True,
                Account.payment_due_day.isnot(None),
            )
        )
        .order_by(Account.name)
    )

    rows = []
    calendar_due_map: dict[date, list[dict]] = {}
    for account, latest_balance in accounts_result:
        next_due_date = _next_due_date(today, int(account.payment_due_day))
        rows.append(
            await _build_payment_row(
                db,
                account,
                latest_balance,
                next_due_date,
                today,
                allow_partial_statement_estimate=True,
            )
        )

        display_due_date = _date_for_day(display_year, display_month, int(account.payment_due_day))
        calendar_row = await _build_payment_row(
            db,
            account,
            latest_balance,
            display_due_date,
            today,
            allow_partial_statement_estimate=False,
        )
        calendar_due_map.setdefault(display_due_date, []).append(calendar_row)

    rows.sort(key=lambda row: (row["due_date"], row["account_name"].lower()))
    for due_rows in calendar_due_map.values():
        due_rows.sort(key=lambda row: (row["due_date"], row["account_name"].lower()))

    calendar_weeks = []
    for week in monthcalendar(display_year, display_month):
        cells = []
        for day in week:
            if day == 0:
                cells.append(None)
                continue
            cell_date = date(display_year, display_month, day)
            due_rows = calendar_due_map.get(cell_date, [])
            total_due = sum(
                (row["amount_due"] or Decimal("0")) for row in due_rows if row["amount_due"] is not None
            )
            cells.append(
                {
                    "date": cell_date,
                    "day": day,
                    "is_today": cell_date == today,
                    "due_rows": due_rows,
                    "due_count": len(due_rows),
                    "total_due": total_due,
                }
            )
        calendar_weeks.append(cells)

    prev_year, prev_month = _previous_month(display_year, display_month)
    next_year, next_month = _next_month(display_year, display_month)

    return templates.TemplateResponse(
        "payments/index.html",
        {
            "request": request,
            "rows": rows,
            "today": today,
            "display_year": display_year,
            "display_month": display_month,
            "display_month_label": date(display_year, display_month, 1).strftime("%B %Y"),
            "prev_year": prev_year,
            "prev_month": prev_month,
            "next_year": next_year,
            "next_month": next_month,
            "calendar_weeks": calendar_weeks,
        },
    )


@router.get("/{account_id}/estimated-drilldown", response_class=HTMLResponse)
async def estimated_payment_drilldown(
    request: Request,
    account_id: str,
    due_date: str = Query(...),
    db: AsyncSession = Depends(get_db),
):
    account_uuid = parse_uuid(account_id)  # malformed -> 404, like every other path ID

    try:
        due_date_value = date.fromisoformat(due_date)
        # Year 1 made the statement-close lookup build year 0 (a 500).
        if not 1900 <= due_date_value.year <= 2100:
            raise ValueError
    except ValueError:
        return HTMLResponse("Invalid due date", status_code=400)

    account_result = await db.execute(
        select(Account).where(Account.id == account_uuid)
    )
    account = account_result.scalar_one_or_none()
    if not account:
        return HTMLResponse("Account not found", status_code=404)
    if not account.statement_close_day:
        return HTMLResponse("Statement close day not configured for this account", status_code=400)

    statement_close_date = _statement_close_for_due(due_date_value, int(account.statement_close_day))
    previous_close = _previous_close(statement_close_date, int(account.statement_close_day))
    statement_start = previous_close + timedelta(days=1)
    statement_end = statement_close_date

    # The same rows as the estimate on the Payments page (C-10).
    transactions = await _statement_transactions(db, account, statement_start, statement_end)

    net_amount = sum((txn.amount for txn in transactions), Decimal("0"))
    estimated_due = _estimated_due_from_net(account, net_amount)

    normalized_rows = []
    normalized_total = Decimal("0")
    total_new_charges = Decimal("0")
    total_payments_credits = Decimal("0")
    for txn in transactions:
        due_impact = _due_impact_for_amount(account, txn.amount)
        normalized_rows.append(
            {
                "date": txn.date,
                "description": txn.display_description,
                "raw_amount": txn.amount,
                "due_impact": due_impact,
            }
        )
        normalized_total += due_impact
        if due_impact > 0:
            total_new_charges += due_impact
        elif due_impact < 0:
            total_payments_credits += abs(due_impact)

    return templates.TemplateResponse(
        "payments/partials/estimated_drilldown.html",
        {
            "request": request,
            "account": account,
            "due_date": due_date_value,
            "statement_start": statement_start,
            "statement_end": statement_end,
            "transactions": transactions,
            "normalized_rows": normalized_rows,
            "normalized_total": normalized_total,
            "total_new_charges": total_new_charges,
            "total_payments_credits": total_payments_credits,
            "net_amount": net_amount,
            "estimated_due": estimated_due,
            "is_asset_account": account.is_asset,
        },
    )
