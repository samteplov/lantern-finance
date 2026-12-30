import csv
import io
import uuid
from app.periods import month_nav, parse_period
from app.csv_utils import spreadsheet_text
from datetime import date
from typing import Literal
from fastapi import APIRouter, Depends, Request, Query, HTTPException
from fastapi.responses import HTMLResponse, RedirectResponse, StreamingResponse
from app.template_utils import Jinja2Templates
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from app.database import get_db
from app.services.transaction_filters import apply_filters
from app.services.calculations import CalculationService
from app.services.annual_reports import AnnualReportService, ASSET_GROUPS
from app.models import Transaction, Account, Category
from app.timeutils import local_today

router = APIRouter(prefix="/reports")
templates = Jinja2Templates(directory="app/templates")


@router.get("/annual", response_class=HTMLResponse)
async def annual_report(
    request: Request,
    db: AsyncSession = Depends(get_db),
    year: int | None = Query(None, ge=1, le=9999),
):
    today = local_today()
    year = year if year is not None else today.year
    if year > today.year:
        raise HTTPException(status_code=422, detail="Select the current year or a past year")
    service = AnnualReportService(db)
    years = await service.available_years(today)
    report = await service.get_report(year, today)
    return templates.TemplateResponse(
        "reports/annual.html",
        {"request": request, "report": report, "years": sorted(set(years + [year]), reverse=True)},
    )


@router.get("/annual/drilldown", response_class=HTMLResponse)
async def annual_drilldown(
    request: Request,
    year: int = Query(..., ge=1, le=9999),
    metric: Literal["income", "spending", "income_less_spending", "contribution", "employer_match", "withdrawal", "net"] = Query(...),
    month: int | None = Query(None, ge=1, le=12),
    category_id: str | None = None,
    account_id: uuid.UUID | None = None,
    asset_group: str | None = None,
    db: AsyncSession = Depends(get_db),
):
    if asset_group is not None and asset_group not in ASSET_GROUPS:
        raise HTTPException(422, "Invalid asset group")
    try:
        category = (uuid.UUID(category_id) if category_id and category_id != "uncategorized" else category_id)
        data = await AnnualReportService(db).get_drilldown(
            year, metric, month, category, account_id, asset_group)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    return templates.TemplateResponse("reports/partials/annual_drilldown.html",
                                      {"request": request, "detail": data})


@router.get("/", response_class=HTMLResponse)
async def reports_index(
    request: Request,
    db: AsyncSession = Depends(get_db),
    year: int | None = Query(None, ge=1900, le=9999),
    month: int | None = Query(None, ge=1, le=12),
    period: str | None = None,
):
    today = local_today()

    if period:
        year, month = parse_period(period, today)

    if year is None:
        year = today.year
    if month is None:
        month = today.month

    calc_service = CalculationService(db)

    # Get monthly spending
    monthly = await calc_service.get_monthly_spending(
        year,
        month,
        respect_show_transactions=True,
    )

    # Cash-flow Sankey, built from the same monthly totals shown above it so
    # the two never disagree.
    income_sources = await calc_service.get_monthly_income_sources(
        year,
        month,
        respect_show_transactions=True,
    )
    contribution_breakdown = await calc_service.get_monthly_contribution_breakdown(year, month)
    cash_flow_sankey = CalculationService.build_cash_flow_sankey(
        monthly, income_sources, contribution_breakdown
    )

    # Get net worth history
    net_worth_history = await calc_service.get_net_worth_history(days=365)

    # Get current balances for asset breakdown
    balances = await calc_service.get_current_balances()

    # UI-40: the shared month navigator (UI-23's "older month is shown" holds:
    # the picker shows whatever month the page shows).
    nav = month_nav(year, month, "/reports/", today=today)

    return templates.TemplateResponse(
        "reports/index.html",
        {
            "request": request,
            "monthly": monthly,
            "cash_flow_sankey": cash_flow_sankey,
            "net_worth_history": net_worth_history,
            "balances": balances,
            "nav": nav,
            "selected_year": year,
            "selected_month": month,
        },
    )


@router.get("/monthly")
async def monthly_report(
    year: int | None = Query(None, ge=1900, le=9999),
    month: int | None = Query(None, ge=1, le=12),
):
    """Old chart fragment nothing linked to any more (UI-28): send a bookmark
    to the Reports page for the same month."""
    query = f"?year={year}&month={month}" if year and month else ""
    return RedirectResponse(url=f"/reports/{query}", status_code=303)


@router.get("/drilldown", response_class=HTMLResponse)
async def monthly_metric_drilldown(
    request: Request,
    db: AsyncSession = Depends(get_db),
    year: int = Query(..., ge=1900, le=9999),
    month: int = Query(..., ge=1, le=12),
    metric: Literal["income", "spending", "savings_investments", "contributions"] = Query(...),
):
    calc_service = CalculationService(db)
    normalized_metric = "investment_contributions" if metric == "contributions" else metric
    data = await calc_service.get_monthly_metric_transactions(
        year,
        month,
        normalized_metric,
        respect_show_transactions=True,
    )

    month_label = date(year, month, 1).strftime("%B %Y")

    return templates.TemplateResponse(
        "reports/partials/drilldown.html",
        {
            "request": request,
            "drilldown": data,
            "month_label": month_label,
        },
    )


@router.get("/monthly-comparison", response_class=HTMLResponse)
async def monthly_comparison(
    request: Request,
    db: AsyncSession = Depends(get_db),
    months: int = Query(12, ge=3, le=24),
):
    calc_service = CalculationService(db)
    matrix = await calc_service.get_monthly_comparison(
        months=months,
        respect_show_transactions=True,
    )
    return templates.TemplateResponse(
        "reports/monthly_comparison.html",
        {
            "request": request,
            "matrix": matrix,
            "selected_month_count": months,
        },
    )


@router.get("/monthly-comparison/drilldown", response_class=HTMLResponse)
async def monthly_comparison_drilldown(
    request: Request,
    db: AsyncSession = Depends(get_db),
    year: int = Query(..., ge=1900, le=9999),
    month: int = Query(..., ge=1, le=12),
    section: Literal[
        "income",
        "spending",
        "contributions",
        "rental_income",
        "rental_expense",
    ] = Query(...),
    category_id: str | None = Query(None),
    bucket: str | None = Query(None),
):
    calc_service = CalculationService(db)
    drilldown = await calc_service.get_monthly_comparison_drilldown(
        year=year,
        month=month,
        section=section,
        category_id=category_id,
        bucket=bucket,
        respect_show_transactions=True,
    )
    month_label = date(year, month, 1).strftime("%B %Y")
    return templates.TemplateResponse(
        "reports/partials/drilldown.html",
        {
            "request": request,
            "drilldown": {
                **drilldown,
                "metric": (
                    "investment_contributions"
                    if section == "contributions"
                    else section
                ),
            },
            "month_label": month_label,
        },
    )


@router.get("/net-worth", response_class=HTMLResponse)
async def net_worth_report(
    request: Request,
    db: AsyncSession = Depends(get_db),
):
    calc_service = CalculationService(db)
    net_worth_history = await calc_service.get_net_worth_history(days=730)
    balances = await calc_service.get_current_balances()
    monthly_latest: dict[str, dict] = {}
    for point in net_worth_history:
        month_key = point["full_date"][:7]  # YYYY-MM
        monthly_latest[month_key] = point
    monthly_history = sorted(
        monthly_latest.values(),
        key=lambda point: point["full_date"],
    )

    return templates.TemplateResponse(
        "reports/net_worth.html",
        {
            "request": request,
            "net_worth_history": net_worth_history,
            "monthly_history": monthly_history,
            "balances": balances,
        },
    )


@router.get("/export/transactions")
async def export_transactions(
    db: AsyncSession = Depends(get_db),
    start_date: date | None = None,
    end_date: date | None = None,
    account_id: uuid.UUID | None = None,
    category_id: str | None = None,
    search: str | None = None,
    amount_type: str | None = None,
    transfer: str | None = None,
):
    query = (
        select(
            Transaction,
            Account.name.label("account_name"),
            Category.name.label("category_name"),
            Account.is_active.label("account_active"),
        )
        .join(Account, Transaction.account_id == Account.id)
        .outerjoin(Category, Transaction.category_id == Category.id)
        .order_by(Transaction.date.desc())
    )

    if account_id:
        query = query.where(Transaction.account_id == account_id)

    # The Transactions page's filters (UI-33), so "Export CSV" there exports
    # what's on screen. Hidden rows and inactive accounts are still included.
    query = apply_filters(
        query, category_id=category_id, search=search, start_date=start_date,
        end_date=end_date, amount_type=amount_type, transfer=transfer,
    )

    result = await db.execute(query)

    output = io.StringIO()
    writer = csv.writer(output)
    # The export has every transaction, including hidden ones and those in
    # disabled accounts, which the app's totals leave out. The last two columns
    # mark them so a spreadsheet sum can match (ROADMAP B-21). They are added at
    # the end so the existing six columns keep their positions.
    writer.writerow(["Date", "Account", "Description", "Amount", "Category", "Is Transfer",
                     "Hidden", "Account Active"])

    for txn, account_name, category_name, account_active in result:
        writer.writerow([
            txn.date.isoformat(),
            spreadsheet_text(account_name),
            spreadsheet_text(txn.display_description),
            str(txn.amount),
            spreadsheet_text(category_name),
            "Yes" if txn.is_transfer else "No",
            "Yes" if txn.is_hidden else "No",
            "Yes" if account_active else "No",
        ])

    output.seek(0)
    return StreamingResponse(
        iter([output.getvalue()]),
        media_type="text/csv",
        headers={"Content-Disposition": "attachment; filename=transactions.csv"},
    )
