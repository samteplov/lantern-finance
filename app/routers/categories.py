import uuid
from fastapi import APIRouter, Depends, Request, Form, Query
from fastapi.responses import HTMLResponse, PlainTextResponse, RedirectResponse
from app.colors import clean_color
from app.flash import flash
from app.text import check_length, column_limit
from app.ids import parse_uuid
from app.template_utils import Jinja2Templates
from sqlalchemy import select, func
from sqlalchemy.ext.asyncio import AsyncSession
from app.database import get_db
from app.models import Account, Budget, Category, CategoryRule, Transaction
from app.services.categorizer import Categorizer, InvalidRulePatternError, validate_rule_pattern
from app.services.rule_preview import preview_rule, suggest_pattern

# category_rules.pattern is String(255); priority is an Integer column (a
# bigger number was a 500 on Postgres). No real rule needs more than this.
MAX_PATTERN_LENGTH = column_limit(CategoryRule.pattern)
MAX_PRIORITY = 1_000_000

router = APIRouter(prefix="/categories")
templates = Jinja2Templates(directory="app/templates")
INVESTMENT_FLOW_TYPES = {
    Category.INVESTMENT_FLOW_NONE,
    Category.INVESTMENT_FLOW_CONTRIBUTION,
    Category.INVESTMENT_FLOW_EMPLOYER_MATCH,
    Category.INVESTMENT_FLOW_WITHDRAWAL,
}


async def _resolve_parent(
    db: AsyncSession, parent_id: str | None, category_id: uuid.UUID | None = None
) -> tuple[uuid.UUID | None, HTMLResponse | None]:
    """Validate a submitted parent: it must exist, be top-level, and not be the category itself.

    The form offers exactly these choices; this enforces them for crafted requests,
    which used to store a self-parent or fail on the foreign key with a 500.
    """
    if not parent_id:
        return None, None
    try:
        parent_uuid = uuid.UUID(parent_id.strip())
    except ValueError:
        return None, HTMLResponse("Invalid parent category", status_code=400)
    if parent_uuid == category_id:
        return None, HTMLResponse("A category can't be its own parent", status_code=400)
    parent = await db.get(Category, parent_uuid)
    if parent is None:
        return None, HTMLResponse("Parent category not found", status_code=400)
    if parent.parent_id is not None:
        return None, HTMLResponse("Parent must be a top-level category", status_code=400)
    return parent_uuid, None


@router.get("/", response_class=HTMLResponse)
async def categories_list(
    request: Request,
    db: AsyncSession = Depends(get_db),
):
    # Get categories with transaction count and rule count
    result = await db.execute(
        select(
            Category,
            func.count(func.distinct(Transaction.id)).label("txn_count"),
            func.count(func.distinct(CategoryRule.id)).label("rule_count"),
        )
        .select_from(Category)
        # Counted the way /transactions?category_id= lists them, which the
        # count links to (UI-35): active accounts with "Show Txns" on.
        .outerjoin(
            Transaction,
            (Transaction.category_id == Category.id)
            & Transaction.account_id.in_(
                select(Account.id)
                .where(Account.is_active == True, Account.show_transactions == True)  # noqa: E712
                .scalar_subquery()
            ),
        )
        .outerjoin(CategoryRule, CategoryRule.category_id == Category.id)
        .group_by(Category.id)
        .order_by(Category.name)
    )

    categories = []
    for category, txn_count, rule_count in result:
        categories.append({
            "id": str(category.id),
            "name": category.name,
            "color": category.color,
            "rule_count": rule_count,
            "include_in_income": category.include_in_income,
            "include_in_spending": category.include_in_spending,
            "investment_flow_type": category.investment_flow_type,
            "include_in_real_estate_income": category.include_in_real_estate_income,
            "include_in_real_estate_expense": category.include_in_real_estate_expense,
            "transaction_count": txn_count,
            "parent_id": str(category.parent_id) if category.parent_id else None,
            "flag_warnings": category.flag_warnings,
            "_flags": (category.include_in_income, category.include_in_spending,
                       category.investment_flow_type, category.include_in_real_estate_income,
                       category.include_in_real_estate_expense),
        })

    # C-18: a subcategory rolls up into its parent only in the totals its own
    # flags put it in. Say so when they differ, rather than changing saved flags.
    by_id = {c["id"]: c for c in categories}
    for c in categories:
        parent = by_id.get(c["parent_id"]) if c["parent_id"] else None
        c["rollup_note"] = (
            f"Counted differently from {parent['name']}: it adds into {parent['name']} "
            "only in the totals its own Income / Spending / flow / rental settings count it in."
            if parent and parent["_flags"] != c["_flags"] else None)
    for c in categories:
        c.pop("_flags")

    return templates.TemplateResponse(
        "categories/index.html",
        {"request": request, "categories": categories},
    )


@router.get("/new", response_class=HTMLResponse)
async def new_category_form(
    request: Request,
    db: AsyncSession = Depends(get_db),
):
    # Get parent categories
    result = await db.execute(
        select(Category).where(Category.parent_id.is_(None)).order_by(Category.name)
    )
    parent_categories = result.scalars().all()

    return templates.TemplateResponse(
        "categories/partials/form.html",
        {"request": request, "category": None, "parent_categories": parent_categories},
    )


async def _name_problem(db, name: str, current: Category | None = None):
    """(clean name, None), or (None, 400 response): an empty name, or one another
    category already has (they'd be indistinguishable in every dropdown). An
    existing duplicate pair can still be recoloured or re-flagged: only a
    changed name is checked."""
    clean = (name or "").strip()
    if not clean:
        return None, HTMLResponse("Name is required.", status_code=400)
    try:
        check_length(clean, Category.name, "Name")
    except ValueError as exc:
        return None, PlainTextResponse(str(exc), status_code=400)
    key = clean.casefold()
    if current is not None and current.name.strip().casefold() == key:
        return clean, None
    # Compared in Python: SQLite's lower() folds only ASCII and trim() only spaces.
    others = (await db.execute(select(Category.id, Category.name))).all()
    if any(name.strip().casefold() == key for cid, name in others if current is None or cid != current.id):
        # Plain text: the dialog shows it with textContent and the error toast
        # reads it in an inert document, so the name appears exactly as typed.
        return None, PlainTextResponse(
            f"A category named \u201c{clean}\u201d already exists.", status_code=400
        )
    return clean, None


@router.post("/", response_class=HTMLResponse)
async def create_category(
    request: Request,
    db: AsyncSession = Depends(get_db),
    name: str = Form(...),
    color: str = Form("#6B7280"),
    parent_id: str = Form(None),
    include_in_income: bool = Form(False),
    include_in_spending: bool = Form(False),
    investment_flow_type: str = Form(Category.INVESTMENT_FLOW_NONE),
    include_in_real_estate_income: bool = Form(False),
    include_in_real_estate_expense: bool = Form(False),
):
    if investment_flow_type not in INVESTMENT_FLOW_TYPES:
        return HTMLResponse("Invalid investment flow type", status_code=400)
    conflicts = Category.flag_conflicts(include_in_income, include_in_spending, investment_flow_type)
    if conflicts:
        # Refused rather than silently fixed: changing a category's flags changes
        # every past month that uses it, so the user decides (C-13).
        return HTMLResponse(" ".join(conflicts), status_code=400)
    name, error = await _name_problem(db, name)
    if error:
        return error
    try:
        color = clean_color(color)
    except ValueError as exc:
        return PlainTextResponse(str(exc), status_code=400)
    parent_uuid, error = await _resolve_parent(db, parent_id)
    if error:
        return error

    category = Category(
        name=name,
        color=color,
        parent_id=parent_uuid,
        include_in_income=include_in_income,
        include_in_spending=include_in_spending,
        investment_flow_type=investment_flow_type,
        include_in_real_estate_income=include_in_real_estate_income,
        include_in_real_estate_expense=include_in_real_estate_expense,
    )
    db.add(category)
    await db.commit()

    return HTMLResponse(
        headers={"HX-Redirect": "/categories"},
        content="",
    )


@router.get("/{category_id}/edit", response_class=HTMLResponse)
async def edit_category_form(
    request: Request,
    category_id: str,
    db: AsyncSession = Depends(get_db),
):
    result = await db.execute(
        select(Category).where(Category.id == parse_uuid(category_id))
    )
    category = result.scalar_one_or_none()

    if not category:
        return HTMLResponse("Category not found", status_code=404)

    # Get parent categories (excluding current)
    result = await db.execute(
        select(Category)
        .where(Category.parent_id.is_(None))
        .where(Category.id != category.id)
        .order_by(Category.name)
    )
    parent_categories = result.scalars().all()

    return templates.TemplateResponse(
        "categories/partials/form.html",
        {"request": request, "category": category, "parent_categories": parent_categories},
    )


@router.put("/{category_id}", response_class=HTMLResponse)
async def update_category(
    request: Request,
    category_id: str,
    db: AsyncSession = Depends(get_db),
    name: str = Form(...),
    color: str = Form("#6B7280"),
    parent_id: str = Form(None),
    include_in_income: bool = Form(False),
    include_in_spending: bool = Form(False),
    investment_flow_type: str = Form(Category.INVESTMENT_FLOW_NONE),
    include_in_real_estate_income: bool = Form(False),
    include_in_real_estate_expense: bool = Form(False),
):
    result = await db.execute(
        select(Category).where(Category.id == parse_uuid(category_id))
    )
    category = result.scalar_one_or_none()

    if not category:
        return HTMLResponse("Category not found", status_code=404)
    if investment_flow_type not in INVESTMENT_FLOW_TYPES:
        return HTMLResponse("Invalid investment flow type", status_code=400)
    conflicts = Category.flag_conflicts(include_in_income, include_in_spending, investment_flow_type)
    flags_changed = (include_in_income, include_in_spending, investment_flow_type) != (
        category.include_in_income, category.include_in_spending, category.investment_flow_type)
    if conflicts and flags_changed:
        # Refused rather than silently fixed (C-13). Saving an existing
        # conflicting category with its flags unchanged (a rename, a new color)
        # is allowed: fixing the flags changes every past month that uses it,
        # so that's the user's call, and the Categories page flags it.
        return HTMLResponse(" ".join(conflicts), status_code=400)
    name, error = await _name_problem(db, name, category)
    if error:
        return error
    if color != category.color:   # an unchanged colour saves as it is (a rename)
        try:
            color = clean_color(color)
        except ValueError as exc:
            return PlainTextResponse(str(exc), status_code=400)
    parent_uuid, error = await _resolve_parent(db, parent_id, category.id)
    if error:
        return error
    if parent_uuid is not None and parent_uuid != category.parent_id:
        # Categories nest one level. Giving a parent to a category that has
        # subcategories made three levels, which nothing else handles.
        has_children = await db.scalar(
            select(func.count()).select_from(Category).where(Category.parent_id == category.id)
        )
        if has_children:
            return HTMLResponse(
                "This category has subcategories, so it can't be moved under another one. "
                "Move its subcategories first.",
                status_code=400,
            )

    category.name = name
    category.color = color
    category.parent_id = parent_uuid
    category.include_in_income = include_in_income
    category.include_in_spending = include_in_spending
    category.investment_flow_type = investment_flow_type
    category.include_in_real_estate_income = include_in_real_estate_income
    category.include_in_real_estate_expense = include_in_real_estate_expense

    await db.commit()

    return HTMLResponse(
        headers={"HX-Redirect": "/categories"},
        content="",
    )


@router.post("/recategorize-all", response_class=HTMLResponse)
async def recategorize_all(
    request: Request,
    db: AsyncSession = Depends(get_db),
):
    """Re-apply all category matching rules to eligible transactions."""
    categorizer = Categorizer(db)
    count = await categorizer.recategorize_all_transactions()

    return templates.TemplateResponse(
        "categories/partials/recategorize_result.html",
        {"request": request, "count": count},
    )


async def _render_rules_panel(
    request: Request,
    db: AsyncSession,
    category_id: str,
    edit_rule_id: str | None = None,
):
    result = await db.execute(select(Category).where(Category.id == parse_uuid(category_id)))
    category = result.scalar_one_or_none()
    if not category:
        return HTMLResponse("Category not found", status_code=404)

    rules_result = await db.execute(
        select(CategoryRule).where(CategoryRule.category_id == category.id)
    )
    rules = rules_result.scalars().all()
    exclusion_rules = [r for r in rules if r.is_exclusion]
    include_rules = sorted(
        (r for r in rules if not r.is_exclusion),
        key=lambda r: (r.priority, -len(r.pattern), r.created_at),
    )

    edit_rule = None
    if edit_rule_id:
        edit_rule = next((r for r in rules if str(r.id) == edit_rule_id), None)

    return templates.TemplateResponse(
        "categories/partials/rules_panel.html",
        {
            "request": request,
            "category": category,
            "exclusion_rules": exclusion_rules,
            "include_rules": include_rules,
            "edit_rule": edit_rule,
            "match_types": sorted(CategoryRule.ALL_MATCH_TYPES),
        },
    )


@router.get("/{category_id}/rules", response_class=HTMLResponse)
async def category_rules_panel(
    request: Request,
    category_id: str,
    db: AsyncSession = Depends(get_db),
):
    return await _render_rules_panel(request, db, category_id)


@router.get("/{category_id}/rules/{rule_id}/edit", response_class=HTMLResponse)
async def edit_category_rule_form(
    request: Request,
    category_id: str,
    rule_id: str,
    db: AsyncSession = Depends(get_db),
):
    return await _render_rules_panel(request, db, category_id, edit_rule_id=rule_id)


async def _add_rule(db, category_id, pattern, match_type, is_exclusion, priority):
    """Validate and save a rule, then re-run the rules. Returns (message,
    status) on a problem, else None."""
    if match_type not in CategoryRule.ALL_MATCH_TYPES:
        return "Invalid match type", 400
    normalized_pattern = pattern.strip()
    if not normalized_pattern:
        return "Pattern is required", 400
    if len(normalized_pattern) > MAX_PATTERN_LENGTH:
        return f"Pattern must be {MAX_PATTERN_LENGTH} characters or fewer.", 400
    try:
        validate_rule_pattern(match_type, normalized_pattern)
    except InvalidRulePatternError as exc:
        return str(exc), 400

    category = (await db.execute(select(Category).where(Category.id == parse_uuid(category_id)))).scalar_one_or_none()
    if not category:
        return "Category not found", 404

    db.add(
        CategoryRule(
            category_id=category.id,
            pattern=normalized_pattern,
            match_type=match_type,
            is_exclusion=is_exclusion,
            priority=priority,
        )
    )
    await db.commit()

    await Categorizer(db).recategorize_all_transactions()
    return None


@router.get("/rules/preview", response_class=HTMLResponse)
async def rule_preview(
    request: Request,
    db: AsyncSession = Depends(get_db),
    pattern: str = Query("", max_length=MAX_PATTERN_LENGTH),
    match_type: str = Query(CategoryRule.MATCH_CONTAINS),
    is_exclusion: bool = Query(False),
    category_id: str | None = Query(None),
):
    """Live "matches N transactions" under the rule form (UI-41)."""
    target = None
    if category_id:
        try:
            target = uuid.UUID(category_id)
        except ValueError:
            target = None
    preview = await preview_rule(db, pattern, match_type, target)
    return templates.TemplateResponse(
        "categories/partials/rule_preview.html",
        {"request": request, "preview": preview, "pattern": pattern.strip(), "is_exclusion": is_exclusion},
    )


@router.get("/rules/new", response_class=HTMLResponse)
async def new_rule_from_transaction(
    request: Request,
    db: AsyncSession = Depends(get_db),
    txn: str = Query(...),
):
    """"Create rule from this transaction" (UI-41): the pattern starts from its
    description and the category from its category."""
    transaction = await db.get(Transaction, parse_uuid(txn, status_code=400))
    if transaction is None:
        return HTMLResponse("Transaction not found", status_code=404)
    categories = (await db.execute(select(Category).order_by(Category.name))).scalars().all()
    return templates.TemplateResponse(
        "categories/rule_from_transaction.html",
        {
            "request": request,
            "transaction": transaction,
            "categories": categories,
            "pattern": suggest_pattern(transaction.description)[:MAX_PATTERN_LENGTH],
            "match_types": sorted(CategoryRule.ALL_MATCH_TYPES),
            "match_type": CategoryRule.MATCH_CONTAINS,
            "error": None,
        },
    )


@router.post("/rules", response_class=HTMLResponse)
async def create_rule_from_transaction(
    request: Request,
    db: AsyncSession = Depends(get_db),
    category_id: str = Form(...),
    pattern: str = Form(...),
    match_type: str = Form(CategoryRule.MATCH_CONTAINS),
    priority: int = Form(100, ge=-MAX_PRIORITY, le=MAX_PRIORITY),
    txn: str = Form(""),
):
    parse_uuid(category_id, status_code=400)
    error = await _add_rule(db, category_id, pattern, match_type, False, priority)
    back = "/transactions"
    try:
        back = f"/transactions?txn={uuid.UUID(txn)}" if txn else back
    except ValueError:
        pass
    if error:
        transaction = await db.get(Transaction, uuid.UUID(txn)) if back != "/transactions" else None
        categories = (await db.execute(select(Category).order_by(Category.name))).scalars().all()
        return templates.TemplateResponse(
            "categories/rule_from_transaction.html",
            {"request": request, "transaction": transaction, "categories": categories,
             "pattern": pattern, "match_types": sorted(CategoryRule.ALL_MATCH_TYPES),
             "match_type": match_type, "selected_category": category_id, "priority": priority,
             "error": error[0]},
            status_code=error[1],
        )
    flash(request, "Rule added and rules re-applied.")
    return RedirectResponse(url=back, status_code=303)


@router.post("/{category_id}/rules", response_class=HTMLResponse)
async def create_category_rule(
    request: Request,
    category_id: str,
    db: AsyncSession = Depends(get_db),
    pattern: str = Form(...),
    match_type: str = Form(CategoryRule.MATCH_CONTAINS),
    is_exclusion: bool = Form(False),
    priority: int = Form(100, ge=-MAX_PRIORITY, le=MAX_PRIORITY),
):
    error = await _add_rule(db, category_id, pattern, match_type, is_exclusion, priority)
    if error:
        return HTMLResponse(error[0], status_code=error[1])
    return await _render_rules_panel(request, db, category_id)


@router.put("/{category_id}/rules/{rule_id}", response_class=HTMLResponse)
async def update_category_rule(
    request: Request,
    category_id: str,
    rule_id: str,
    db: AsyncSession = Depends(get_db),
    pattern: str = Form(...),
    match_type: str = Form(...),
    is_exclusion: bool = Form(False),
    priority: int = Form(100, ge=-MAX_PRIORITY, le=MAX_PRIORITY),
):
    if match_type not in CategoryRule.ALL_MATCH_TYPES:
        return HTMLResponse("Invalid match type", status_code=400)
    normalized_pattern = pattern.strip()
    if not normalized_pattern:
        return HTMLResponse("Pattern is required", status_code=400)
    if len(normalized_pattern) > MAX_PATTERN_LENGTH:
        return HTMLResponse(f"Pattern must be {MAX_PATTERN_LENGTH} characters or fewer.", status_code=400)
    try:
        validate_rule_pattern(match_type, normalized_pattern)
    except InvalidRulePatternError as exc:
        return HTMLResponse(str(exc), status_code=400)

    result = await db.execute(
        select(CategoryRule).where(
            CategoryRule.id == parse_uuid(rule_id),
            CategoryRule.category_id == parse_uuid(category_id),
        )
    )
    rule = result.scalar_one_or_none()
    if not rule:
        return HTMLResponse("Rule not found", status_code=404)

    rule.pattern = normalized_pattern
    rule.match_type = match_type
    rule.is_exclusion = is_exclusion
    rule.priority = priority
    await db.commit()

    await Categorizer(db).recategorize_all_transactions()
    return await _render_rules_panel(request, db, category_id)


@router.delete("/{category_id}/rules/{rule_id}", response_class=HTMLResponse)
async def delete_category_rule(
    request: Request,
    category_id: str,
    rule_id: str,
    db: AsyncSession = Depends(get_db),
):
    result = await db.execute(
        select(CategoryRule).where(
            CategoryRule.id == parse_uuid(rule_id),
            CategoryRule.category_id == parse_uuid(category_id),
        )
    )
    rule = result.scalar_one_or_none()
    if not rule:
        return HTMLResponse("Rule not found", status_code=404)

    await db.delete(rule)
    await db.commit()

    await Categorizer(db).recategorize_all_transactions()
    return await _render_rules_panel(request, db, category_id)


@router.get("/{category_id}/delete", response_class=HTMLResponse)
async def delete_category_form(
    request: Request,
    category_id: str,
    db: AsyncSession = Depends(get_db),
):
    """The delete dialog (UI-18): what goes with the category, and where its
    transactions go instead of always to Uncategorized."""
    category = await db.get(Category, parse_uuid(category_id))
    if not category:
        return HTMLResponse("Category not found", status_code=404)

    async def count(stmt) -> int:
        return int(await db.scalar(stmt) or 0)

    others = (await db.execute(
        select(Category).where(Category.id != category.id).order_by(Category.name)
    )).scalars().all()
    return templates.TemplateResponse(
        "categories/partials/delete_form.html",
        {
            "request": request,
            "category": category,
            "others": others,
            "transaction_count": await count(
                select(func.count()).where(Transaction.category_id == category.id)),
            "rule_count": await count(
                select(func.count()).where(CategoryRule.category_id == category.id)),
            "budget_count": await count(
                select(func.count()).where(Budget.category_id == category.id)),
            "child_count": await count(
                select(func.count()).where(Category.parent_id == category.id)),
        },
    )


@router.delete("/{category_id}", response_class=HTMLResponse)
async def delete_category(
    request: Request,
    category_id: str,
    db: AsyncSession = Depends(get_db),
    move_to: str | None = Query(None),
):
    result = await db.execute(
        select(Category).where(Category.id == parse_uuid(category_id))
    )
    category = result.scalar_one_or_none()

    if not category:
        return HTMLResponse("Category not found", status_code=404)

    # UI-18: move the transactions to another category, or (the default, as
    # before) leave them uncategorized. A move is a manual category choice,
    # so it locks them against rule re-runs like any hand edit.
    # htmx 1.9 sends a DELETE's form fields in the body, not the URL.
    move_to = (await request.form()).get("move_to") or move_to
    target = None
    if move_to:
        target = await db.get(Category, parse_uuid(move_to, status_code=400))
        if target is None or target.id == category.id:
            return HTMLResponse("Choose another category to move the transactions to.", status_code=400)
    values = ({"category_id": target.id, "category_locked": True, "auto_categorized": False}
              if target else {"category_id": None})
    moved = await db.scalar(select(func.count()).where(Transaction.category_id == category.id)) or 0
    await db.execute(
        Transaction.__table__.update()
        .where(Transaction.category_id == category.id)
        .values(**values)
    )

    # Subcategories move to the top level. The ORM already does this by loading
    # `children` on delete; doing it in SQL keeps it true if that relationship
    # ever gets passive_deletes (categories.parent_id has no ON DELETE).
    await db.execute(
        Category.__table__.update()
        .where(Category.parent_id == category.id)
        .values(parent_id=None)
    )

    # budgets.category_id has a plain FK (no ON DELETE), so a budgeted
    # category would otherwise fail to delete with an IntegrityError.
    await db.execute(Budget.__table__.delete().where(Budget.category_id == category.id))

    name = category.name
    await db.delete(category)
    await db.commit()

    if target is not None:
        flash(request, f"Deleted {name}; moved {moved} transaction{'s' if moved != 1 else ''} to {target.name}.")
    else:
        flash(request, f"Deleted {name}.")
    return HTMLResponse(
        headers={"HX-Redirect": "/categories"},
        content="",
    )
