import uuid
from datetime import date
from decimal import Decimal, InvalidOperation

from app.money import parse_money
from fastapi import APIRouter, Depends, Form, Query, Request
from fastapi.responses import HTMLResponse
from app.template_utils import Jinja2Templates
from sqlalchemy import and_, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.flash import flash
from app.periods import month_nav, parse_period
from app.models import Account, Budget, Category, Transaction
from app.services.category_rollup import CategoryTree, budget_actuals

router = APIRouter(prefix="/budgets")
templates = Jinja2Templates(directory="app/templates")


@router.get("/", response_class=HTMLResponse)
async def budgets_index(
    request: Request,
    db: AsyncSession = Depends(get_db),
    period: str | None = Query(None),
):
    year, month = parse_period(period)
    month_start = date(year, month, 1)
    month_end = (
        date(year + 1, 1, 1) if month == 12 else date(year, month + 1, 1)
    )

    budgets_result = await db.execute(
        select(Budget, Category)
        .join(Category, Budget.category_id == Category.id)
        .order_by(Category.name)
    )
    budgets = budgets_result.all()

    categories_result = await db.execute(
        select(Category)
        .where(Category.include_in_spending == True)
        .order_by(Category.name)
    )
    spending_categories = categories_result.scalars().all()

    spending_result = await db.execute(
        select(
            Transaction.category_id.label("category_id"),
            func.sum(Transaction.amount).label("net_amount"),
        )
        .join(Account, Transaction.account_id == Account.id)
        .where(
            and_(
                Transaction.date >= month_start,
                Transaction.date < month_end,
                Transaction.is_transfer == False,
                Transaction.is_hidden == False,
                Account.is_active == True,
                Account.show_transactions == True,
                Transaction.category_id.isnot(None),
            )
        )
        .group_by(Transaction.category_id)
    )
    actual_by_category = {
        row.category_id: (abs(row.net_amount) if row.net_amount and row.net_amount < 0 else Decimal("0"))
        for row in spending_result
    }

    # C-18: a budget includes its subcategories' spending.
    tree = await CategoryTree.load(db)
    rolled = budget_actuals([category.id for _, category in budgets], actual_by_category, tree)
    rows = []
    total_budget = Decimal("0")
    total_actual = rolled["total_actual"]
    budgeted_category_ids: set[uuid.UUID] = set()

    for budget, category in budgets:
        actual = rolled["per_budget"][str(category.id)]
        children = [tree.nodes[key].name for key in tree.nodes
                    if tree.nodes[key].parent == str(category.id)]
        remaining = budget.monthly_amount - actual
        utilization_pct = (
            (actual / budget.monthly_amount * 100)
            if budget.monthly_amount > 0
            else Decimal("0")
        )
        budgeted_category_ids.add(category.id)
        if str(category.id) not in rolled["nested"]:
            total_budget += budget.monthly_amount
        rows.append(
            {
                "budget_id": str(budget.id),
                "category_id": str(category.id),
                "category_name": category.name,
                "category_color": category.color,
                "monthly_amount": budget.monthly_amount,
                "actual_spend": actual,
                "remaining": remaining,
                "utilization_pct": float(utilization_pct),
                "includes": sorted(children),
                "inside_budgeted_parent": str(category.id) in rolled["nested"],
            }
        )

    unbudgeted = []
    for category in spending_categories:
        if category.id in budgeted_category_ids or str(category.id) in rolled["covered"]:
            continue
        actual = actual_by_category.get(category.id, Decimal("0"))
        if actual <= 0:
            continue
        unbudgeted.append(
            {
                "category_id": str(category.id),
                "category_name": category.name,
                "category_color": category.color,
                "actual_spend": actual,
            }
        )

    unbudgeted.sort(key=lambda item: item["actual_spend"], reverse=True)
    rows.sort(key=lambda item: item["actual_spend"], reverse=True)

    # UI-40: budgets can be set ahead, so later months are offered too.
    nav = month_nav(year, month, "/budgets/", allow_future=True)
    remaining_total = total_budget - total_actual

    return templates.TemplateResponse(
        "budgets/index.html",
        {
            "request": request,
            "rows": rows,
            "unbudgeted": unbudgeted,
            "spending_categories": spending_categories,
            "nav": nav,
            "selected_period": f"{year:04d}-{month:02d}",
            "selected_label": date(year, month, 1).strftime("%B %Y"),
            "total_budget": total_budget,
            "total_actual": total_actual,
            "remaining_total": remaining_total,
        },
    )


@router.post("/", response_class=HTMLResponse)
async def upsert_budget(
    request: Request,
    category_id: str = Form(...),
    monthly_amount: str = Form(...),
    db: AsyncSession = Depends(get_db),
):
    try:
        category_uuid = uuid.UUID(category_id)
        # parse_money rejects NaN/Infinity and values too large for the column.
        amount = parse_money(monthly_amount, "Budget amount")
        if amount < 0:
            raise ValueError
    except (ValueError, InvalidOperation):
        return HTMLResponse("Invalid budget amount", status_code=400)

    category_result = await db.execute(
        select(Category).where(Category.id == category_uuid)
    )
    category = category_result.scalar_one_or_none()
    if not category:
        return HTMLResponse("Category not found", status_code=404)

    existing_result = await db.execute(
        select(Budget).where(Budget.category_id == category_uuid)
    )
    budget = existing_result.scalar_one_or_none()
    if budget:
        budget.monthly_amount = amount
    else:
        db.add(Budget(category_id=category_uuid, monthly_amount=amount))

    await db.commit()
    flash(request, "Budget saved.")
    # HX-Refresh reloads the page the user is on, keeping ?period= (UI-4).
    return HTMLResponse(headers={"HX-Refresh": "true"}, content="")


@router.post("/{budget_id}/update", response_class=HTMLResponse)
async def update_budget(
    request: Request,
    budget_id: str,
    monthly_amount: str = Form(...),
    db: AsyncSession = Depends(get_db),
):
    try:
        budget_uuid = uuid.UUID(budget_id)
        # parse_money rejects NaN/Infinity and values too large for the column.
        amount = parse_money(monthly_amount, "Budget amount")
        if amount < 0:
            raise ValueError
    except (ValueError, InvalidOperation):
        return HTMLResponse("Invalid budget amount", status_code=400)

    result = await db.execute(select(Budget).where(Budget.id == budget_uuid))
    budget = result.scalar_one_or_none()
    if not budget:
        return HTMLResponse("Budget not found", status_code=404)

    budget.monthly_amount = amount
    await db.commit()
    flash(request, "Budget updated.")
    # HX-Refresh reloads the page the user is on, keeping ?period= (UI-4).
    return HTMLResponse(headers={"HX-Refresh": "true"}, content="")


@router.delete("/{budget_id}", response_class=HTMLResponse)
async def delete_budget(
    request: Request,
    budget_id: str,
    db: AsyncSession = Depends(get_db),
):
    try:
        budget_uuid = uuid.UUID(budget_id)
    except ValueError:
        return HTMLResponse("Invalid budget id", status_code=400)

    result = await db.execute(select(Budget).where(Budget.id == budget_uuid))
    budget = result.scalar_one_or_none()
    if not budget:
        return HTMLResponse("Budget not found", status_code=404)

    await db.delete(budget)
    await db.commit()
    flash(request, "Budget deleted.")
    # HX-Refresh reloads the page the user is on, keeping ?period= (UI-4).
    return HTMLResponse(headers={"HX-Refresh": "true"}, content="")
