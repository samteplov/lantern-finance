import uuid
from urllib.parse import urlencode
from datetime import date, timedelta
from decimal import Decimal
from fastapi import APIRouter, Depends, Request, Query, Form
from fastapi.responses import HTMLResponse
from app.text import column_limit
from app.ids import parse_uuid
from app.template_utils import Jinja2Templates
from sqlalchemy import select, or_, func
from sqlalchemy.ext.asyncio import AsyncSession
from app.database import get_db
from app.services.sync import SyncService
from app.flash import flash
from app.services.transaction_filters import TRANSFER_FILTERS, apply_filters, parse_date
from app.models import Transaction, Account, Category
from app.services.categorizer import Categorizer
from app.money import parse_money
from app.timeutils import local_today

MAX_DESCRIPTION_LENGTH = column_limit(Transaction.description)
MIN_TXN_DATE = date(1900, 1, 1)
MAX_TXN_DATE = date(2100, 12, 31)

router = APIRouter(prefix="/transactions")
templates = Jinja2Templates(directory="app/templates")


def _serialize_transaction_row(transaction, account_name: str, category_name: str | None) -> dict:
    return {
        "id": str(transaction.id),
        "date": transaction.date,
        "description": transaction.display_description,
        "original_description": transaction.description,
        "amount": transaction.amount,
        "account": account_name,
        "account_id": str(transaction.account_id),
        "category": category_name,
        "category_id": str(transaction.category_id) if transaction.category_id else None,
        "is_manual_entry": transaction.simplefin_id is None,
        "is_transfer": transaction.is_transfer,
        "is_hidden": transaction.is_hidden,
        "notes": transaction.notes,
        "auto_categorized": transaction.auto_categorized,
        # Reset to Auto is offered for any hand-picked category, including a
        # deliberate Uncategorized, so a lock can always be released.
        "manually_categorized": transaction.category_locked
        or (transaction.category_id is not None and not transaction.auto_categorized),
    }


async def _find_potential_duplicate_transactions(
    db: AsyncSession,
    account_id: str,
    parsed_date: date,
    parsed_amount: Decimal,
    normalized_description: str,
) -> list[dict]:
    duplicate_window_start = parsed_date - timedelta(days=3)
    duplicate_window_end = parsed_date + timedelta(days=3)

    result = await db.execute(
        select(Transaction, Category.name.label("category_name"))
        .outerjoin(Category, Transaction.category_id == Category.id)
        .where(Transaction.account_id == parse_uuid(account_id))
        .where(Transaction.date >= duplicate_window_start)
        .where(Transaction.date <= duplicate_window_end)
        .where(Transaction.amount == parsed_amount)
        .where(
            or_(
                # autoescape: a "%" or "_" typed in the description is literal.
                Transaction.description.icontains(normalized_description, autoescape=True),
                Transaction.clean_description.icontains(normalized_description, autoescape=True),
            )
        )
        .order_by(Transaction.date.desc(), Transaction.created_at.desc())
        .limit(5)
    )

    duplicates = []
    for transaction, category_name in result:
        duplicates.append(
            {
                "id": str(transaction.id),
                "date": transaction.date,
                "description": transaction.display_description,
                "amount": transaction.amount,
                "category": category_name,
                "is_manual_entry": transaction.simplefin_id is None,
            }
        )

    return duplicates


async def _parse_category_id(db: AsyncSession, raw: str | None) -> uuid.UUID | None:
    """A submitted category ID: None when blank, else an existing category's UUID.

    Raises ValueError for a malformed or unknown ID. Both used to reach the
    database: a malformed one raised in uuid.UUID() and an unknown one broke the
    foreign key on Postgres, each a 500 (ROADMAP B-4).
    """
    value = (raw or "").strip()
    if not value:
        return None
    try:
        parsed = uuid.UUID(value)
    except ValueError:
        raise ValueError("Invalid category selection.") from None
    if await db.get(Category, parsed) is None:
        raise ValueError("Invalid category selection.")
    return parsed


# Sortable columns and the direction a first click picks (UI-16).
SORT_COLUMNS = {"date": "desc", "description": "asc", "account": "asc", "category": "asc", "amount": "desc"}


def _sort_order(sort: str, direction: str):
    """ORDER BY for the list; ties fall back to newest first, then id, so
    pages don't overlap."""
    column = {
        "date": Transaction.date,
        "description": func.lower(func.coalesce(Transaction.clean_description, Transaction.description)),
        "account": func.lower(Account.name),
        "category": func.lower(func.coalesce(Category.name, "")),
        "amount": Transaction.amount,
    }[sort or "date"]
    descending = (direction or SORT_COLUMNS[sort or "date"]) == "desc"
    return [column.desc() if descending else column.asc(),
            Transaction.date.desc(), Transaction.created_at.desc(), Transaction.id]


def _export_url(filter_params: dict) -> str:
    """The CSV export of what the list shows (UI-33). The export types its
    account_id strictly, so a malformed one (which the list ignores) is left out."""
    params = {k: v for k, v in filter_params.items() if k not in ("sort", "dir", "txn")}
    try:
        uuid.UUID(params.get("account_id", ""))
    except ValueError:
        params.pop("account_id", None)
    return "/reports/export/transactions" + ("?" + urlencode(params) if params else "")


@router.get("/", response_class=HTMLResponse)
async def transactions_list(
    request: Request,
    db: AsyncSession = Depends(get_db),
    page: int = Query(1, ge=1, le=1_000_000),   # a huge page overflowed OFFSET (a 500)
    per_page: int = Query(50, ge=10, le=100),
    account_id: str | None = Query(None),
    category_id: str | None = Query(None),
    search: str | None = Query(None),
    start_date: str | None = Query(None),
    end_date: str | None = Query(None),
    amount_type: str | None = Query(None),
    transfer: str | None = Query(None),
    sort: str | None = Query(None),
    dir: str | None = Query(None),
    txn: str | None = Query(None),
):
    # UI-16: sort by a column; unknown values fall back to newest first.
    sort = (sort or "").strip()
    if sort not in SORT_COLUMNS:
        sort = ""
    direction = (dir or "").strip()
    if direction not in ("asc", "desc"):
        direction = ""
    # "only" / "exclude"; anything else (including blank) shows both, like
    # an unknown amount_type.
    transfer = (transfer or "").strip()
    if transfer not in TRANSFER_FILTERS:
        transfer = ""

    # Build query
    query = (
        select(Transaction, Account.name.label("account_name"), Category.name.label("category_name"))
        .join(Account, Transaction.account_id == Account.id)
        .outerjoin(Category, Transaction.category_id == Category.id)
    )

    # UI-16: one transaction, e.g. "Edit" from a drilldown, shown wherever it
    # lives and whatever the other filters say. Malformed: ignored.
    single_txn = None
    if txn and txn.strip():
        try:
            single_txn = uuid.UUID(txn.strip())
        except ValueError:
            single_txn = None
    if single_txn is not None:
        query = query.where(Transaction.id == single_txn)
    else:
        query = query.where(Account.is_active == True)

    # Apply filters
    if single_txn is not None:
        pass
    elif account_id:
        # When filtering by specific account, show transactions regardless of show_transactions setting
        try:
            query = query.where(Transaction.account_id == uuid.UUID(account_id.strip()))
        except ValueError:
            pass
    elif single_txn is None:
        # Only show transactions from accounts with show_transactions enabled
        # (a single transaction asked for by id shows wherever it lives).
        query = query.where(Account.show_transactions == True)

    # The page's own filters; the CSV export applies the same ones (UI-33).
    parsed_start_date = parse_date(start_date)
    parsed_end_date = parse_date(end_date)
    if single_txn is None:
        query = apply_filters(
            query, category_id=category_id, search=search, start_date=parsed_start_date,
            end_date=parsed_end_date, amount_type=amount_type, transfer=transfer,
        )

    # Get total count
    count_query = select(func.count()).select_from(query.subquery())
    total = (await db.execute(count_query)).scalar_one()

    # Paginate
    query = (
        query.order_by(*_sort_order(sort, direction))
        .offset((page - 1) * per_page)
        .limit(per_page)
    )

    result = await db.execute(query)
    transactions = [
        _serialize_transaction_row(txn, account_name, category_name)
        for txn, account_name, category_name in result
    ]

    # Get filter options
    accounts_result = await db.execute(
        select(Account).where(Account.is_active == True).order_by(Account.name)
    )
    accounts = accounts_result.scalars().all()

    categories_result = await db.execute(select(Category).order_by(Category.name))
    categories = categories_result.scalars().all()

    total_pages = (total + per_page - 1) // per_page

    # Build filter query string for pagination links
    # urlencode so searches like "AT&T" or "C++" survive into page links.
    filter_params = {}
    if account_id and account_id.strip():
        filter_params["account_id"] = account_id.strip()
    if category_id and category_id.strip():
        filter_params["category_id"] = category_id.strip()
    if search and search.strip():
        filter_params["search"] = search.strip()
    if parsed_start_date:
        filter_params["start_date"] = parsed_start_date.isoformat()
    if parsed_end_date:
        filter_params["end_date"] = parsed_end_date.isoformat()
    if amount_type and amount_type.strip():
        filter_params["amount_type"] = amount_type.strip()
    if transfer:
        filter_params["transfer"] = transfer
    if sort:
        filter_params["sort"] = sort
    if direction:
        filter_params["dir"] = direction
    if single_txn is not None:
        filter_params["txn"] = str(single_txn)
    filter_query = "&" + urlencode(filter_params) if filter_params else ""

    # Calculate date ranges for quick filters
    today = local_today()
    # Previous month
    first_of_this_month = today.replace(day=1)
    prev_month_end = first_of_this_month - timedelta(days=1)
    prev_month_start = prev_month_end.replace(day=1)

    filters = {
        "account_id": filter_params.get("account_id"),
        "category_id": filter_params.get("category_id"),
        "search": filter_params.get("search"),
        "start_date": filter_params.get("start_date"),
        "end_date": filter_params.get("end_date"),
        "amount_type": filter_params.get("amount_type"),
        "transfer": transfer or None,
        "sort": sort or None,
        "dir": direction or None,
        "txn": str(single_txn) if single_txn else None,
    }

    def sort_url(column: str) -> str:
        """Header link: sort by this column, flipping the direction when it's
        already the sort column. Keeps the filters; back to page 1."""
        current_dir = direction or SORT_COLUMNS[sort or "date"]
        if (sort or "date") == column:
            new_dir = "asc" if current_dir == "desc" else "desc"
        else:
            new_dir = SORT_COLUMNS[column]
        return quick_url(sort=column, dir=new_dir)

    def sort_state(column: str) -> str | None:
        """aria-sort for a header: "ascending"/"descending" on the sort column."""
        if (sort or "date") != column:
            return None
        return "ascending" if (direction or SORT_COLUMNS[sort or "date"]) == "asc" else "descending"

    def quick_url(**changes) -> str:
        """The list URL with these filters changed and the rest kept (UI-3).
        A value of None removes that filter; the page always resets to 1."""
        # A quick filter leaves the one-transaction view (UI-16): txn skips filters.
        params = {k: v for k, v in filter_params.items() if k != "txn" or "txn" in changes}
        for key, value in changes.items():
            if value is None:
                params.pop(key, None)
            else:
                params[key] = value
        return "/transactions" + ("?" + urlencode(params) if params else "")

    context = {
        "request": request,
        "transactions": transactions,
        "accounts": accounts,
        "categories": categories,
        "page": page,
        "total_pages": total_pages,
        "total": total,
        "filter_query": filter_query,
        "filters": filters,
        "quick_url": quick_url,
        "sort_url": sort_url,
        "sort_state": sort_state,
        "export_url": _export_url(filter_params),
        # Quick filter date helpers
        "today": today,
        "prev_month_start": prev_month_start,
        "prev_month_end": prev_month_end,
        "timedelta": timedelta,
    }

    # A history restore (Back after a cache miss) replaces the whole body, so it
    # needs the full page, not the list partial.
    is_partial = bool(request.headers.get("HX-Request")) and not request.headers.get("HX-History-Restore-Request")
    if is_partial:
        # UI-21 / UI-3: also refresh the header count and the filter form,
        # which sit outside #transactions-content. Not the form when it sent
        # the request: replacing it would drop focus and anything typed since.
        context["oob_total"] = True
        context["oob_filters"] = request.headers.get("HX-Trigger") != "transactions-filter-form"
    response = templates.TemplateResponse(
        "transactions/partials/list.html" if is_partial else "transactions/index.html",
        context,
    )
    # UI-22: the same URL returns a fragment or the full page depending on this
    # header, so caches (and the browser's Back) must keep them apart.
    response.headers["Vary"] = "HX-Request, HX-History-Restore-Request"
    return response


@router.get("/new", response_class=HTMLResponse)
async def new_manual_transaction_form(
    request: Request,
    db: AsyncSession = Depends(get_db),
):
    accounts_result = await db.execute(
        select(Account)
        .where(Account.is_active == True)
        .order_by(Account.name)
    )
    categories_result = await db.execute(select(Category).order_by(Category.name))

    return templates.TemplateResponse(
        "transactions/partials/new_form.html",
        {
            "request": request,
            "accounts": accounts_result.scalars().all(),
            "categories": categories_result.scalars().all(),
            "error": None,
            "duplicate_matches": [],
            "form": {},
        },
    )


@router.post("/manual", response_class=HTMLResponse)
async def create_manual_transaction(
    request: Request,
    db: AsyncSession = Depends(get_db),
    account_id: str = Form(...),
    txn_date: str = Form(...),
    description: str = Form(...),
    amount: str = Form(...),
    category_id: str = Form(None),
    is_transfer: bool = Form(False),
    confirm_duplicate: str = Form("false"),
):
    accounts_result = await db.execute(
        select(Account)
        .where(Account.is_active == True)
        .order_by(Account.name)
    )
    accounts = accounts_result.scalars().all()
    account_ids = {str(account.id) for account in accounts}

    categories_result = await db.execute(select(Category).order_by(Category.name))
    categories = categories_result.scalars().all()

    error = None
    parsed_date = None
    parsed_amount = None

    if account_id not in account_ids:
        error = "Please select a valid active account."

    if not error:
        try:
            parsed_date = date.fromisoformat((txn_date or "").strip())
            # Year 1 or 9999 overflowed the duplicate check's ±3-day window (a 500).
            if not MIN_TXN_DATE <= parsed_date <= MAX_TXN_DATE:
                raise ValueError
        except ValueError:
            error = "Please enter a valid date."

    if not error:
        try:
            parsed_amount = parse_money(amount)
        except ValueError as exc:
            error = str(exc)

    normalized_description = (description or "").strip()
    if not error and not normalized_description:
        error = "Description is required."
    if not error and len(normalized_description) > MAX_DESCRIPTION_LENGTH:
        error = f"Description must be {MAX_DESCRIPTION_LENGTH} characters or fewer."

    parsed_category_id = None
    if not error:
        try:
            parsed_category_id = await _parse_category_id(db, category_id)
        except ValueError as exc:
            error = str(exc)

    if error:
        return templates.TemplateResponse(
            "transactions/partials/new_form.html",
            {
                "request": request,
                "accounts": accounts,
                "categories": categories,
                "error": error,
                "duplicate_matches": [],
                "form": {
                    "account_id": account_id,
                    "txn_date": txn_date,
                    "description": description,
                    "amount": amount,
                    "category_id": category_id,
                    "is_transfer": is_transfer,
                },
            },
            # 200, not 400: htmx doesn't swap a 4xx, so the error shown in the
            # dialog (and the form as typed) would be lost behind a generic toast.
        )

    duplicate_matches = await _find_potential_duplicate_transactions(
        db=db,
        account_id=account_id,
        parsed_date=parsed_date,
        parsed_amount=parsed_amount,
        normalized_description=normalized_description,
    )
    if duplicate_matches and confirm_duplicate.lower() != "true":
        return templates.TemplateResponse(
            "transactions/partials/new_form.html",
            {
                "request": request,
                "accounts": accounts,
                "categories": categories,
                "error": None,
                "duplicate_matches": duplicate_matches,
                "form": {
                    "account_id": account_id,
                    "txn_date": txn_date,
                    "description": description,
                    "amount": amount,
                    "category_id": category_id,
                    "is_transfer": is_transfer,
                    "confirm_duplicate": True,
                },
            },
        )

    transaction = Transaction(
        account_id=parse_uuid(account_id, status_code=400),
        date=parsed_date,
        amount=parsed_amount,
        description=normalized_description,
        clean_description=normalized_description,
        category_id=parsed_category_id,
        auto_categorized=False,
        is_transfer=is_transfer,
    )
    db.add(transaction)
    await db.commit()

    return HTMLResponse(
        headers={"HX-Redirect": f"/transactions?account_id={account_id}"},
        content="",
    )


@router.get("/{transaction_id}/edit", response_class=HTMLResponse)
async def edit_transaction_form(
    request: Request,
    transaction_id: str,
    db: AsyncSession = Depends(get_db),
):
    result = await db.execute(
        select(Transaction).where(Transaction.id == parse_uuid(transaction_id))
    )
    transaction = result.scalar_one_or_none()

    if not transaction:
        return HTMLResponse("Transaction not found", status_code=404)

    categories_result = await db.execute(select(Category).order_by(Category.name))
    categories = categories_result.scalars().all()

    return templates.TemplateResponse(
        "transactions/partials/edit_row.html",
        {
            "request": request,
            "transaction": transaction,
            "categories": categories,
        },
    )


@router.get("/{transaction_id}/row", response_class=HTMLResponse)
async def transaction_row(
    request: Request,
    transaction_id: str,
    db: AsyncSession = Depends(get_db),
):
    """Render a single read-only row (used by Cancel in the inline editor)."""
    try:
        parsed_id = uuid.UUID(transaction_id)
    except ValueError:
        return HTMLResponse("Transaction not found", status_code=404)
    result = await db.execute(
        select(Transaction, Account.name.label("account_name"), Category.name.label("category_name"))
        .join(Account, Transaction.account_id == Account.id)
        .outerjoin(Category, Transaction.category_id == Category.id)
        .where(Transaction.id == parsed_id)
    )
    row = result.one_or_none()
    if not row:
        return HTMLResponse("Transaction not found", status_code=404)
    transaction, account_name, category_name = row
    return templates.TemplateResponse(
        "transactions/partials/row.html",
        {
            "request": request,
            "transaction": _serialize_transaction_row(transaction, account_name, category_name),
        },
    )


def _apply_inline_edits(transaction, description, notes, date_value, amount) -> None:
    """Description and note on any row; date and amount on manual entries only.

    On a synced row the description edit sets clean_description (what the app
    shows); the bank's original stays in description, which rules match, and
    clearing the edit brings back sync's cleaned version of it. On a manual
    entry it edits description itself. Raises ValueError with a message for the user.
    """
    if description is not None:
        text = " ".join(description.split())[:500]
        if transaction.simplefin_id is None:
            # A manual entry's description is the user's own: edit it, so rules
            # and the duplicate check see the new text. Blank keeps it.
            if text:
                transaction.description = text
                transaction.clean_description = None
        elif text and text != transaction.description:
            transaction.clean_description = text
        else:
            # Cleared: back to what sync shows for the bank's description.
            transaction.clean_description = SyncService._clean_description(transaction.description)
    if notes is not None:
        transaction.notes = notes.strip()[:2000] or None
    # A manual entry's form always sends both; a blank one keeps the value.
    date_value = date_value if date_value and date_value.strip() else None
    amount = amount if amount and amount.strip() else None
    if date_value is None and amount is None:
        return
    if transaction.simplefin_id is not None:
        raise ValueError("Only manual transactions can change their date or amount.")
    if date_value is not None:
        try:
            transaction.date = date.fromisoformat(date_value.strip())
        except ValueError:
            raise ValueError("Enter a valid date.") from None
    if amount is not None:
        transaction.amount = parse_money(amount)  # ValueError with a message


@router.put("/{transaction_id}", response_class=HTMLResponse)
async def update_transaction(
    request: Request,
    transaction_id: str,
    db: AsyncSession = Depends(get_db),
    category_id: str = Form(None),
    is_transfer: bool = Form(False),
):
    # UI-16 inline edits, read from the raw form: FastAPI turns an empty optional
    # field into "not sent", and an emptied note or description must clear it.
    # A field left out of the form (older callers) is unchanged.
    form = await request.form()
    description, notes, date_value, amount = (
        form.get(name) for name in ("description", "notes", "date", "amount"))
    result = await db.execute(
        select(Transaction, Account.name.label("account_name"))
        .join(Account, Transaction.account_id == Account.id)
        .where(Transaction.id == parse_uuid(transaction_id))
    )
    row = result.one_or_none()

    if not row:
        return HTMLResponse("Transaction not found", status_code=404)

    transaction, account_name = row
    try:
        new_category_id = await _parse_category_id(db, category_id)
    except ValueError as exc:
        return HTMLResponse(str(exc), status_code=400)
    try:
        _apply_inline_edits(transaction, description, notes, date_value, amount)
    except ValueError as exc:
        return HTMLResponse(str(exc), status_code=400)
    # The edit form always posts the current category. Only treat it as a
    # manual override when it actually changed, so toggling Transfer doesn't
    # pin a rule-assigned category and hide it from future rule re-runs.
    if new_category_id != transaction.category_id:
        transaction.category_id = new_category_id
        transaction.auto_categorized = False
        transaction.category_locked = True
    transaction.is_transfer = is_transfer

    await db.commit()

    # Get category name
    category_name = None
    if transaction.category_id:
        cat_result = await db.execute(
            select(Category.name).where(Category.id == transaction.category_id)
        )
        category_name = cat_result.scalar_one_or_none()

    return templates.TemplateResponse(
        "transactions/partials/row.html",
        {
            "request": request,
            "transaction": _serialize_transaction_row(transaction, account_name, category_name),
        },
    )


@router.post("/{transaction_id}/reset-category", response_class=HTMLResponse)
async def reset_transaction_category(
    request: Request,
    transaction_id: str,
    db: AsyncSession = Depends(get_db),
):
    """Release a manually-set category back to rule-based auto-categorization
    and immediately re-run matching against the current rules."""
    result = await db.execute(
        select(Transaction, Account.name.label("account_name"))
        .join(Account, Transaction.account_id == Account.id)
        .where(Transaction.id == parse_uuid(transaction_id))
    )
    row = result.one_or_none()

    if not row:
        return HTMLResponse("Transaction not found", status_code=404)

    transaction, account_name = row
    categorizer = Categorizer(db)
    matched_category_id = await categorizer.categorize(transaction.description)
    transaction.category_id = matched_category_id
    transaction.auto_categorized = matched_category_id is not None
    transaction.category_locked = False

    await db.commit()

    category_name = None
    if transaction.category_id:
        cat_result = await db.execute(
            select(Category.name).where(Category.id == transaction.category_id)
        )
        category_name = cat_result.scalar_one_or_none()

    return templates.TemplateResponse(
        "transactions/partials/row.html",
        {
            "request": request,
            "transaction": _serialize_transaction_row(transaction, account_name, category_name),
        },
    )


@router.post("/bulk-categorize", response_class=HTMLResponse)
async def bulk_categorize(
    request: Request,
    db: AsyncSession = Depends(get_db),
    transaction_ids: list[str] = Form(...),
    category_id: str = Form(None),
):
    try:
        parsed_category_id = await _parse_category_id(db, category_id)
    except ValueError as exc:
        return HTMLResponse(str(exc), status_code=400)
    valid_ids = []
    for txn_id in transaction_ids:
        try:
            valid_ids.append(uuid.UUID(txn_id))
        except ValueError:
            continue
    # One UPDATE for the whole selection (PERF-5), not a query per row.
    if valid_ids:
        await db.execute(
            Transaction.__table__.update()
            .where(Transaction.id.in_(valid_ids))
            .values(category_id=parsed_category_id, auto_categorized=False, category_locked=True)
        )
    await db.commit()

    return HTMLResponse(
        headers={"HX-Refresh": "true"},
        content="",
    )


@router.post("/bulk-update", response_class=HTMLResponse)
async def bulk_update_transactions(
    request: Request,
    db: AsyncSession = Depends(get_db),
    transaction_ids: list[str] = Form(...),
    category_id: str = Form("__keep__"),
    transaction_type: str = Form("keep"),
    visibility_action: str = Form("keep"),
):
    valid_ids = []
    for txn_id in transaction_ids:
        try:
            valid_ids.append(uuid.UUID(txn_id))
        except ValueError:
            continue

    if not valid_ids:
        return HTMLResponse("No valid transactions selected", status_code=400)
    if (category_id, transaction_type, visibility_action) == ("__keep__", "keep", "keep"):
        # Used to reload the page silently and clear the selection.
        return HTMLResponse("Choose a change to apply: everything is set to keep.", status_code=400)

    result = await db.execute(
        select(Transaction).where(Transaction.id.in_(valid_ids))
    )
    transactions = result.scalars().all()

    release_to_auto = category_id == "__release_to_auto__"
    parsed_category_id = None
    should_update_category = category_id not in ("__keep__", "__release_to_auto__")
    if should_update_category and category_id != "__uncategorized__":
        try:
            parsed_category_id = await _parse_category_id(db, category_id)
        except ValueError:
            parsed_category_id = None
        if parsed_category_id is None:
            # Blank isn't "uncategorized" here: that has its own value.
            return HTMLResponse("Invalid category", status_code=400)

    categorizer = Categorizer(db) if release_to_auto else None

    for transaction in transactions:
        if release_to_auto:
            matched_category_id = await categorizer.categorize(transaction.description)
            transaction.category_id = matched_category_id
            transaction.auto_categorized = matched_category_id is not None
            transaction.category_locked = False
        elif should_update_category:
            transaction.category_id = parsed_category_id
            transaction.auto_categorized = False
            transaction.category_locked = True

        if transaction_type == "transfer":
            transaction.is_transfer = True
        elif transaction_type == "regular":
            transaction.is_transfer = False

        if visibility_action == "hide":
            transaction.is_hidden = True
        elif visibility_action == "unhide":
            transaction.is_hidden = False

    await db.commit()
    flash(request, f"Updated {len(transactions)} transaction{'s' if len(transactions) != 1 else ''}.")

    return HTMLResponse(
        headers={"HX-Refresh": "true"},
        content="",
    )


@router.post("/{transaction_id}/toggle-hidden", response_class=HTMLResponse)
async def toggle_transaction_hidden(
    request: Request,
    transaction_id: str,
    db: AsyncSession = Depends(get_db),
):
    result = await db.execute(
        select(Transaction, Account.name.label("account_name"))
        .join(Account, Transaction.account_id == Account.id)
        .where(Transaction.id == parse_uuid(transaction_id))
    )
    row = result.one_or_none()

    if not row:
        return HTMLResponse("Transaction not found", status_code=404)

    transaction, account_name = row
    transaction.is_hidden = not transaction.is_hidden
    await db.commit()

    # Get category name
    category_name = None
    if transaction.category_id:
        cat_result = await db.execute(
            select(Category.name).where(Category.id == transaction.category_id)
        )
        category_name = cat_result.scalar_one_or_none()

    return templates.TemplateResponse(
        "transactions/partials/row.html",
        {
            "request": request,
            "transaction": _serialize_transaction_row(transaction, account_name, category_name),
        },
    )


@router.post("/{transaction_id}/delete", response_class=HTMLResponse)
async def delete_manual_transaction(
    request: Request,
    transaction_id: str,
    db: AsyncSession = Depends(get_db),
):
    result = await db.execute(
        select(Transaction).where(Transaction.id == parse_uuid(transaction_id))
    )
    transaction = result.scalar_one_or_none()

    if not transaction:
        return HTMLResponse("Transaction not found", status_code=404)

    if transaction.simplefin_id is not None:
        return HTMLResponse("Only manual transactions can be deleted here.", status_code=400)

    await db.delete(transaction)
    await db.commit()

    flash(request, "Transaction deleted.")
    return HTMLResponse(
        headers={"HX-Refresh": "true"},
        content="",
    )
