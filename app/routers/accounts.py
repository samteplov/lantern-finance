import uuid
from decimal import Decimal
from datetime import timedelta
from fastapi import APIRouter, Depends, Request, Form, Query
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from app.links import clean_link
from app.text import check_length, column_limit, parse_choice
from app.ids import parse_uuid
from app.template_utils import Jinja2Templates
from sqlalchemy import select, func, and_
from sqlalchemy.ext.asyncio import AsyncSession
from app.database import get_db
from app.services.account_merge import MergeError, assess_merge, check_merge
from app.flash import flash
from app.models import (
    Account, AccountType, AssetClass, BalanceSnapshot, Transaction, Holding, Property, RecurringCashFlow,
)
from app.money import parse_money
from app.services.account_deletion import (
    AccountDeletionError,
    assess_account_deletion,
    delete_account,
)
from app.services.holdings_value import manual_holdings_values
from app.timeutils import local_today, utcnow

router = APIRouter(prefix="/accounts")
templates = Jinja2Templates(directory="app/templates")


def _parse_optional_day(value: str | None, field_name: str) -> int | None:
    if value is None or not value.strip():
        return None
    try:
        parsed = int(value)
    except ValueError as exc:
        raise ValueError(f"{field_name} must be a number from 1 to 31") from exc
    if parsed < 1 or parsed > 31:
        raise ValueError(f"{field_name} must be between 1 and 31")
    return parsed


def _parse_optional_amount(value: str | None, field_name: str) -> Decimal | None:
    if value is None or not value.strip():
        return None
    parsed = parse_money(value, field_name)
    if parsed < 0:
        raise ValueError(f"{field_name} cannot be negative")
    return parsed


def _sync_status(account: Account) -> str:
    if account.is_manual:
        return "manual"
    if account.last_sync_error:
        return "error"
    if account.last_synced_at and (utcnow() - account.last_synced_at) <= timedelta(hours=6):
        return "ok"
    return "stale" if account.last_synced_at else "never"


def account_row(account: Account, balance, balance_date) -> dict:
    """One Accounts-page row, for the list and for the row swapped in after
    an edit (UI-1: they were built separately and drifted)."""
    return {
        "id": str(account.id),
        "name": account.name,
        "institution": account.institution,
        "type": account.display_type,
        "account_type": account.account_type.value,
        "asset_class": account.asset_class.value,
        "display_asset_class": account.display_asset_class,
        "is_asset": account.is_asset,
        "is_active": account.is_active,
        "is_manual": account.is_manual,
        "simplefin_id": account.simplefin_id,
        "show_transactions": account.show_transactions,
        "is_liquid": account.is_liquid,
        "is_retirement": account.is_retirement,
        "contributions_from_paycheck": account.contributions_from_paycheck,
        "balance": balance,
        "balance_date": balance_date,
        "last_synced_at": account.last_synced_at,
        "last_sync_error": account.last_sync_error,
        "fixed_monthly_payment": account.fixed_monthly_payment,
        "sync_status": _sync_status(account),
    }


@router.get("/", response_class=HTMLResponse)
async def accounts_list(
    request: Request,
    db: AsyncSession = Depends(get_db),
):
    # Get accounts with latest balance
    subq = (
        select(
            BalanceSnapshot.account_id,
            func.max(BalanceSnapshot.date).label("max_date"),
        )
        .group_by(BalanceSnapshot.account_id)
        .subquery()
    )

    result = await db.execute(
        select(Account, BalanceSnapshot.balance, BalanceSnapshot.date)
        .outerjoin(subq, Account.id == subq.c.account_id)
        .outerjoin(
            BalanceSnapshot,
            and_(
                BalanceSnapshot.account_id == subq.c.account_id,
                BalanceSnapshot.date == subq.c.max_date,
            ),
        )
        .order_by(Account.is_active.desc(), Account.institution, Account.name)
    )

    accounts = []
    rows = result.all()
    holdings_values = await manual_holdings_values(db, [row[0] for row in rows])
    for account, balance, balance_date in rows:
        # Manual investment accounts are worth their holdings (C-8).
        display_balance = holdings_values.get(account.id, balance)

        accounts.append(account_row(account, display_balance, balance_date))

    return templates.TemplateResponse(
        "accounts/index.html",
        {"request": request, "accounts": accounts, **group_accounts(accounts)},
    )


def group_accounts(rows: list[dict]) -> dict:
    """UI-44: active accounts by type (in AccountType order) with the sum of
    the balances shown, and inactive accounts apart, collapsed on the page.
    Display only: the subtotal adds the balances as listed, with their signs."""
    order = {member.value: index for index, member in enumerate(AccountType)}
    groups: dict[str, dict] = {}
    for row in rows:
        if not row["is_active"]:
            continue
        group = groups.setdefault(row["account_type"], {
            "label": row["type"], "accounts": [], "subtotal": Decimal("0"), "unknown": 0,
            "sync_errors": 0})
        group["accounts"].append(row)
        if row["balance"] is None:
            group["unknown"] += 1
        else:
            group["subtotal"] += Decimal(row["balance"])
        if row["sync_status"] == "error":
            group["sync_errors"] += 1
    return {
        "groups": [groups[key] for key in sorted(groups, key=lambda k: order.get(k, len(order)))],
        "inactive_accounts": [row for row in rows if not row["is_active"]],
    }


@router.get("/{account_id}", response_class=HTMLResponse)
async def account_detail(
    request: Request,
    account_id: str,
    db: AsyncSession = Depends(get_db),
):
    result = await db.execute(
        select(Account).where(Account.id == parse_uuid(account_id))
    )
    account = result.scalar_one_or_none()

    if not account:
        return HTMLResponse("Account not found", status_code=404)

    # Get balance history
    balance_result = await db.execute(
        select(BalanceSnapshot)
        .where(BalanceSnapshot.account_id == account.id)
        .order_by(BalanceSnapshot.date.desc())
        .limit(30)
    )
    balance_history = list(reversed(balance_result.scalars().all()))

    # Get recent transactions
    txn_result = await db.execute(
        select(Transaction)
        .where(Transaction.account_id == account.id)
        .order_by(Transaction.date.desc())
        .limit(20)
    )
    transactions = txn_result.scalars().all()

    latest_balance = balance_history[-1].balance if balance_history else None
    merge_candidates_result = await db.execute(
        select(Account)
        .where(
            and_(
                Account.id != account.id,
                Account.is_active == True,
                # check_merge refuses another type: don't offer it.
                Account.account_type == account.account_type,
            )
        )
        .order_by(Account.institution, Account.name)
    )
    merge_candidates = merge_candidates_result.scalars().all()

    return templates.TemplateResponse(
        "accounts/detail.html",
        {
            "request": request,
            "account": account,
            "balance_history": balance_history,
            "transactions": transactions,
            "latest_balance": latest_balance,
            "merge_candidates": merge_candidates,
        },
    )


@router.get("/{account_id}/edit", response_class=HTMLResponse)
async def edit_account_form(
    request: Request,
    account_id: str,
    db: AsyncSession = Depends(get_db),
    after_save: str | None = Query(None),
):
    result = await db.execute(
        select(Account).where(Account.id == parse_uuid(account_id))
    )
    account = result.scalar_one_or_none()

    if not account:
        return HTMLResponse("Account not found", status_code=404)

    return templates.TemplateResponse(
        "accounts/partials/edit_form.html",
        # Opened from a page without the accounts table (Payments' Set Link,
        # the account page): save, then reload that page (UI-5).
        {"request": request, "account": account, "refresh_after_save": after_save == "refresh"},
    )


@router.put("/{account_id}", response_class=HTMLResponse)
async def update_account(
    request: Request,
    account_id: str,
    db: AsyncSession = Depends(get_db),
    name: str = Form(...),
    account_type: str = Form(...),
    asset_class: str = Form("other"),
    is_asset: bool = Form(False),
    is_active: bool = Form(False),
    show_transactions: bool = Form(False),
    is_liquid: bool = Form(False),
    is_retirement: bool = Form(False),
    contributions_from_paycheck: bool = Form(False),
    contributions_from_paycheck_field: str | None = Form(None),
    payment_url: str = Form(""),
    payment_due_day: str = Form(""),
    statement_close_day: str = Form(""),
    fixed_monthly_payment: str = Form(""),
    after_save: str | None = Form(None),
):
    result = await db.execute(
        select(Account).where(Account.id == parse_uuid(account_id))
    )
    account = result.scalar_one_or_none()

    if not account:
        return HTMLResponse("Account not found", status_code=404)

    try:
        parsed_payment_url = clean_link(payment_url, "Payment URL")
        parsed_due_day = _parse_optional_day(payment_due_day, "Payment due day")
        parsed_close_day = _parse_optional_day(statement_close_day, "Statement close day")
        parsed_fixed_payment = _parse_optional_amount(
            fixed_monthly_payment,
            "Fixed monthly payment",
        )
        name = check_length(name.strip(), Account.name, "Name")
        parsed_type = parse_choice(AccountType, account_type, "account type")
        parsed_class = parse_choice(AssetClass, asset_class, "asset class")
    except ValueError as exc:
        return HTMLResponse(str(exc), status_code=400)
    if not name:   # `required` lets a name of spaces through
        return HTMLResponse("Name is required.", status_code=400)

    # The Accounts page groups rows by type and splits active from inactive,
    # with subtotals: a changed row alone would stay in its old group.
    grouping_before = (account.account_type, account.is_active, account.is_asset)
    account.name = name
    account.account_type = parsed_type
    account.asset_class = parsed_class
    account.is_asset = is_asset
    account.is_active = is_active
    account.show_transactions = show_transactions
    account.is_liquid = is_liquid
    account.is_retirement = is_retirement
    # Only forms that include the checkbox may change it (an unticked checkbox
    # isn't submitted, so its absence alone can't mean "off"). An edit form
    # opened before this field existed keeps the saved value.
    if contributions_from_paycheck_field is not None:
        account.contributions_from_paycheck = contributions_from_paycheck
    account.payment_url = parsed_payment_url
    account.payment_due_day = parsed_due_day
    account.statement_close_day = parsed_close_day
    account.fixed_monthly_payment = parsed_fixed_payment

    await db.commit()

    if after_save == "refresh" or grouping_before != (account.account_type, account.is_active, account.is_asset):
        flash(request, "Account saved.")
        return HTMLResponse(headers={"HX-Refresh": "true"}, content="")

    # Return updated row: the same markup and values as the list (UI-1).
    balance_result = await db.execute(
        select(BalanceSnapshot.balance, BalanceSnapshot.date)
        .where(BalanceSnapshot.account_id == account.id)
        .order_by(BalanceSnapshot.date.desc())
        .limit(1)
    )
    balance_row = balance_result.one_or_none()
    balance = balance_row[0] if balance_row else None
    holdings_values = await manual_holdings_values(db, [account])

    return templates.TemplateResponse(
        "accounts/partials/row.html",
        {
            "request": request,
            "account": account_row(
                account,
                holdings_values.get(account.id, balance),
                balance_row[1] if balance_row else None,
            ),
        },
    )


@router.post("/{account_id}/toggle-active", response_class=HTMLResponse)
async def toggle_account_active(
    request: Request,
    account_id: str,
    db: AsyncSession = Depends(get_db),
):
    result = await db.execute(
        select(Account).where(Account.id == parse_uuid(account_id))
    )
    account = result.scalar_one_or_none()

    if not account:
        return HTMLResponse("Account not found", status_code=404)

    account.is_active = not account.is_active
    await db.commit()

    return HTMLResponse(
        headers={"HX-Refresh": "true"},
        content="",
    )


@router.post("/{account_id}/toggle-show-transactions", response_class=HTMLResponse)
async def toggle_show_transactions(
    request: Request,
    account_id: str,
    db: AsyncSession = Depends(get_db),
    show: str | None = Form(None),
    explicit: str | None = Form(None),
):
    result = await db.execute(
        select(Account).where(Account.id == parse_uuid(account_id))
    )
    account = result.scalar_one_or_none()

    if not account:
        return HTMLResponse("Account not found", status_code=404)

    if explicit:
        # The toggle posts the state it now shows (an unchecked box sends no
        # "show"), so a failed or dropped request can't leave the box and the
        # saved setting out of step: the next click sets what the box shows.
        account.show_transactions = show == "true"
    else:
        # Older pages (cached before this change) only ask for a flip.
        account.show_transactions = not account.show_transactions
    await db.commit()

    # UI-37: the toggle already shows the new state, and nothing else on the
    # Accounts page depends on it, so there's nothing to reload.
    return Response(status_code=204)


@router.post("/{account_id}/toggle-sync-mode", response_class=HTMLResponse)
async def toggle_account_sync_mode(
    request: Request,
    account_id: str,
    db: AsyncSession = Depends(get_db),
):
    result = await db.execute(
        select(Account).where(Account.id == parse_uuid(account_id))
    )
    account = result.scalar_one_or_none()

    if not account:
        return HTMLResponse("Account not found", status_code=404)

    if not account.simplefin_id:
        return HTMLResponse(
            "Only SimpleFIN-linked accounts can switch sync mode",
            status_code=400,
        )

    account.is_manual = not account.is_manual
    if account.is_manual:
        # Stop surfacing a stale error badge once syncing is intentionally paused.
        account.last_sync_error = None
    await db.commit()

    return HTMLResponse(
        headers={"HX-Refresh": "true"},
        content="",
    )


@router.get("/new/manual", response_class=HTMLResponse)
async def new_manual_account_form(
    request: Request,
):
    return templates.TemplateResponse(
        "accounts/manual_form.html",
        {"request": request, "account": None},
    )


@router.post("/manual", response_class=HTMLResponse)
async def create_manual_account(
    request: Request,
    db: AsyncSession = Depends(get_db),
    name: str = Form(...),
    institution: str = Form(None),
    account_type: str = Form(...),
    asset_class: str = Form("other"),
    is_asset: bool = Form(False),  # an unticked box isn't sent: unticked means a liability
    initial_balance: str = Form(None),
    payment_url: str = Form(""),
    payment_due_day: str = Form(""),
    statement_close_day: str = Form(""),
    fixed_monthly_payment: str = Form(""),
):
    try:
        parsed_payment_url = clean_link(payment_url, "Payment URL")
        parsed_due_day = _parse_optional_day(payment_due_day, "Payment due day")
        parsed_close_day = _parse_optional_day(statement_close_day, "Statement close day")
        parsed_fixed_payment = _parse_optional_amount(
            fixed_monthly_payment,
            "Fixed monthly payment",
        )
        parsed_initial_balance = (
            parse_money(initial_balance, "Initial balance")
            if initial_balance and initial_balance.strip()
            else None
        )
        name = check_length(name.strip(), Account.name, "Name")
        institution = check_length((institution or "").strip() or None, Account.institution, "Institution")
        parsed_type = parse_choice(AccountType, account_type, "account type")
        parsed_class = parse_choice(AssetClass, asset_class, "asset class")
    except ValueError as exc:
        return HTMLResponse(str(exc), status_code=400)
    if not name:   # `required` lets a name of spaces through
        return HTMLResponse("Name is required.", status_code=400)

    account = Account(
        name=name,
        institution=institution,
        account_type=parsed_type,
        asset_class=parsed_class,
        is_asset=is_asset,
        is_active=True,
        is_manual=True,
        payment_url=parsed_payment_url,
        payment_due_day=parsed_due_day,
        statement_close_day=parsed_close_day,
        fixed_monthly_payment=parsed_fixed_payment,
    )
    db.add(account)
    await db.flush()

    # Add initial balance if provided
    if parsed_initial_balance is not None:
        balance_snapshot = BalanceSnapshot(
            account_id=account.id,
            date=local_today(),
            balance=parsed_initial_balance,
        )
        db.add(balance_snapshot)

    await db.commit()

    # Redirect to holdings page for investment accounts
    if account.account_type == AccountType.INVESTMENT:
        return HTMLResponse(
            headers={"HX-Redirect": f"/holdings/account/{account.id}"},
            content="",
        )

    return HTMLResponse(
        headers={"HX-Redirect": "/accounts"},
        content="",
    )


@router.post("/{account_id}/update-balance", response_class=HTMLResponse)
async def update_manual_balance(
    request: Request,
    account_id: str,
    db: AsyncSession = Depends(get_db),
    balance: str = Form(...),
):
    result = await db.execute(
        select(Account).where(Account.id == parse_uuid(account_id))
    )
    account = result.scalar_one_or_none()

    if not account:
        return HTMLResponse("Account not found", status_code=404)

    if not account.is_manual:
        return HTMLResponse("Only manual accounts can be updated here", status_code=400)

    try:
        parsed_balance = parse_money(balance, "Balance")
    except ValueError as exc:
        return HTMLResponse(str(exc), status_code=400)

    today = local_today()
    existing_result = await db.execute(
        select(BalanceSnapshot).where(
            BalanceSnapshot.account_id == account.id,
            BalanceSnapshot.date == today,
        )
    )
    existing_snapshot = existing_result.scalar_one_or_none()

    # Keep one snapshot per account/day by updating today's row if it already exists.
    if existing_snapshot:
        existing_snapshot.balance = parsed_balance
    else:
        balance_snapshot = BalanceSnapshot(
            account_id=account.id,
            date=today,
            balance=parsed_balance,
        )
        db.add(balance_snapshot)
    await db.commit()

    return HTMLResponse(
        headers={"HX-Refresh": "true"},
        content="",
    )


@router.post("/{account_id}/merge", response_class=HTMLResponse)
async def merge_account(
    request: Request,
    account_id: str,
    target_account_id: str = Form(...),
    db: AsyncSession = Depends(get_db),
):
    try:
        source_id = uuid.UUID(account_id)
        target_id = uuid.UUID(target_account_id)
    except ValueError:
        return HTMLResponse("Invalid account id.", status_code=400)

    if source_id == target_id:
        return HTMLResponse("Choose a different account to merge into.", status_code=400)

    source = await db.get(Account, source_id)
    target = await db.get(Account, target_id)
    # Same refusals as the review page (UI-13). Overlapping SimpleFIN IDs
    # would violate the per-account unique constraint; never discard either
    # transaction to force a merge.
    try:
        await check_merge(db, source, target)
    except MergeError as exc:
        return HTMLResponse(str(exc), status_code=exc.status_code)

    await db.execute(
        Transaction.__table__.update()
        .where(Transaction.account_id == source.id)
        .values(account_id=target.id)
    )

    source_snapshots_result = await db.execute(
        select(BalanceSnapshot).where(BalanceSnapshot.account_id == source.id)
    )
    source_snapshots = source_snapshots_result.scalars().all()

    target_dates_result = await db.execute(
        select(BalanceSnapshot.date).where(BalanceSnapshot.account_id == target.id)
    )
    target_dates = {row[0] for row in target_dates_result.all()}

    for snapshot in source_snapshots:
        if snapshot.date in target_dates:
            await db.delete(snapshot)
            continue
        snapshot.account_id = target.id
        target_dates.add(snapshot.date)

    await db.execute(
        Holding.__table__.update()
        .where(Holding.account_id == source.id)
        .values(account_id=target.id)
    )

    await db.execute(
        Property.__table__.update()
        .where(Property.loan_account_id == source.id)
        .values(loan_account_id=target.id)
    )

    await db.execute(
        RecurringCashFlow.__table__.update()
        .where(RecurringCashFlow.account_id == source.id)
        .values(account_id=target.id)
    )

    # A source still present in the SimpleFIN feed would otherwise be found by
    # simplefin_id on the next sync, reactivated, and have its whole feed
    # re-inserted (the moved rows now belong to target, so ON CONFLICT on
    # (account_id, simplefin_id) no longer dedupes them). Hand the feed link to
    # the target when it has none; otherwise detach the source from sync.
    if source.simplefin_id:
        if target.simplefin_id is None and not target.is_manual:
            source_feed_id = source.simplefin_id
            source.simplefin_id = None
            await db.flush()  # release the unique simplefin_id first
            target.simplefin_id = source_feed_id
        else:
            source.is_manual = True

    if source.payment_url and not target.payment_url:
        target.payment_url = source.payment_url
    if source.payment_due_day and not target.payment_due_day:
        target.payment_due_day = source.payment_due_day
    if source.statement_close_day and not target.statement_close_day:
        target.statement_close_day = source.statement_close_day
    if source.fixed_monthly_payment is not None and target.fixed_monthly_payment is None:
        target.fixed_monthly_payment = source.fixed_monthly_payment
    if source.is_retirement and not target.is_retirement:
        target.is_retirement = True
    if source.contributions_from_paycheck and not target.contributions_from_paycheck:
        target.contributions_from_paycheck = True
    if source.show_transactions and not target.show_transactions:
        target.show_transactions = True
    if (
        target.asset_class in {AssetClass.OTHER, AssetClass.NOT_APPLICABLE}
        and source.asset_class not in {AssetClass.OTHER, AssetClass.NOT_APPLICABLE}
    ):
        target.asset_class = source.asset_class

    source.is_active = False
    source.show_transactions = False
    # Cut the name, not the suffix, so it still fits the column.
    suffix = " (Merged)"
    source.name = source.name[: column_limit(Account.name) - len(suffix)] + suffix

    await db.commit()

    flash(request, f"Merged into {target.name}.")
    return RedirectResponse(url=f"/accounts/{target.id}", status_code=303)


@router.get("/{account_id}/merge", response_class=HTMLResponse)
async def merge_review(
    request: Request,
    account_id: str,
    target_account_id: str | None = Query(None),
    db: AsyncSession = Depends(get_db),
):
    """What a merge would do, before doing it (UI-13), like the delete review."""
    if not target_account_id:
        # Used to be FastAPI's raw 422 JSON page.
        return HTMLResponse("Choose an account to merge into.", status_code=400)
    source = await db.get(Account, parse_uuid(account_id))
    target = await db.get(Account, parse_uuid(target_account_id, status_code=400))
    error, impact = None, None
    try:
        await check_merge(db, source, target)
        impact = await assess_merge(db, source, target)
    except MergeError as exc:
        if exc.status_code == 404:
            return HTMLResponse(str(exc), status_code=404)
        error = str(exc)
    return templates.TemplateResponse(
        "accounts/merge.html",
        {"request": request, "source": source, "target": target, "impact": impact, "error": error},
        status_code=200 if error is None else 409 if "overlapping" in error else 400,
    )


def _parse_account_id(account_id: str) -> uuid.UUID | None:
    try:
        return uuid.UUID(account_id)
    except ValueError:
        return None


async def _render_delete_page(
    request: Request,
    db: AsyncSession,
    account: Account,
    error: str | None = None,
    status_code: int = 200,
):
    impact = await assess_account_deletion(db, account)
    return templates.TemplateResponse(
        "accounts/delete.html",
        {"request": request, "account": account, "impact": impact, "error": error},
        status_code=status_code,
    )


@router.get("/{account_id}/delete", response_class=HTMLResponse)
async def delete_account_preview(
    request: Request,
    account_id: str,
    db: AsyncSession = Depends(get_db),
):
    parsed_id = _parse_account_id(account_id)
    account = await db.get(Account, parsed_id) if parsed_id else None
    if not account:
        return HTMLResponse("Account not found", status_code=404)
    return await _render_delete_page(request, db, account)


@router.post("/{account_id}/delete", response_class=HTMLResponse)
async def delete_account_confirm(
    request: Request,
    account_id: str,
    confirm_name: str = Form(""),
    db: AsyncSession = Depends(get_db),
):
    parsed_id = _parse_account_id(account_id)
    if parsed_id is None:
        return HTMLResponse("Account not found", status_code=404)
    try:
        await delete_account(db, parsed_id, confirm_name)
    except AccountDeletionError as exc:
        account = await db.get(Account, parsed_id)
        if account is None:
            return HTMLResponse(str(exc), status_code=exc.status_code)
        return await _render_delete_page(
            request, db, account, error=str(exc), status_code=exc.status_code
        )
    flash(request, "Account deleted.")
    return RedirectResponse(url="/accounts", status_code=303)
