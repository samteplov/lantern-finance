from urllib.parse import urlencode
from datetime import date
from typing import Literal
import uuid
from fastapi import APIRouter, Depends, Form, Request, Query
from fastapi.responses import HTMLResponse, RedirectResponse
from app.template_utils import Jinja2Templates
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from app.database import get_db
from app.models import Account, AppSettings
from app.services.calculations import CalculationService
from app.services.forecast import ForecastService
from app.periods import month_nav, parse_period
from app.timeutils import describe_utc_time, local_today

router = APIRouter()
templates = Jinja2Templates(directory="app/templates")


@router.get("/", response_class=HTMLResponse)
async def dashboard(
    request: Request,
    db: AsyncSession = Depends(get_db),
    net_worth_window: str = Query("3m"),
    change_window: str = Query("1d"),
    period: str | None = Query(None),
):
    calc_service = CalculationService(db)

    # Get current balances and net worth
    balances = await calc_service.get_current_balances()

    # Get property data for real estate summary
    property_data = await calc_service.get_property_equity_totals()

    # Get asset breakdown (liquid/retirement)
    asset_breakdown = await calc_service.get_asset_breakdown()

    # Get asset class breakdown (cash, stocks, bonds, etc.)
    asset_class_breakdown = await calc_service.get_asset_class_breakdown()

    # The month summary, budget snapshot, top categories and savings flow show
    # this month, or ?period=YYYY-MM (UI-40).
    today = local_today()
    sel_year, sel_month = parse_period(period, today)
    if (sel_year, sel_month) > (today.year, today.month):
        sel_year, sel_month = today.year, today.month
    # Leave out accounts with "Show Txns" off, as Reports, Budgets and the budget
    # widget below already do (ROADMAP C-1). Savings/investment contributions
    # still count every account; get_monthly_spending handles that itself.
    monthly = await calc_service.get_monthly_spending(
        sel_year, sel_month, respect_show_transactions=True
    )
    budget_snapshot = await calc_service.get_budget_snapshot(sel_year, sel_month)

    # Get savings/investments contributions by category type
    savings_investments = await calc_service.get_savings_investments_by_type(
        sel_year,
        sel_month,
    )
    savings_investments_history = await calc_service.get_savings_investments_history(months=6)
    monthly["total_savings_investments"] = savings_investments["net_contributions"]

    # Get recent transactions
    recent_transactions = await calc_service.get_recent_transactions(limit=10)

    forecast_accounts_result = await db.execute(
        select(Account)
        .where(Account.is_active.is_(True), Account.is_asset.is_(True), Account.is_liquid.is_(True))
        .order_by(Account.name)
    )
    forecast_accounts = list(forecast_accounts_result.scalars())
    setting_result = await db.execute(
        select(AppSettings.value).where(AppSettings.key == "dashboard_forecast_account_id")
    )
    configured_account_id = setting_result.scalar_one_or_none()
    selected_forecast_account_id = None
    if configured_account_id:
        try:
            candidate_id = uuid.UUID(configured_account_id)
        except ValueError:
            candidate_id = None
        if candidate_id and any(account.id == candidate_id for account in forecast_accounts):
            selected_forecast_account_id = candidate_id
    forecast = await ForecastService(db).get_forecast(
        days=30,
        account_id=selected_forecast_account_id,
    )
    selected_forecast_account_name = next(
        (account.name for account in forecast_accounts if account.id == selected_forecast_account_id),
        "all liquid accounts",
    )

    # Get net worth history for chart (configurable timeframe)
    window_days = {
        "1m": 30,
        "3m": 90,
        "6m": 180,
        "1y": 365,
        "2y": 730,
        "all": None,
    }
    normalized_window = (net_worth_window or "3m").lower()
    if normalized_window not in window_days:
        normalized_window = "3m"
    net_worth_history = await calc_service.get_net_worth_history(days=window_days[normalized_window])

    change_window_days = {
        "1d": 1,
        "3d": 3,
        "5d": 5,
        "14d": 14,
    }
    normalized_change_window = (change_window or "1d").lower()
    if normalized_change_window not in change_window_days:
        normalized_change_window = "1d"
    selected_change_days = change_window_days[normalized_change_window]
    balance_change_snapshot = await calc_service.get_balance_change_snapshot(selected_change_days)
    market_index_changes = await calc_service.get_market_index_changes(selected_change_days)

    last_sync = (await db.execute(
        select(AppSettings.value).where(AppSettings.key == "last_sync_time")
    )).scalar_one_or_none()

    return templates.TemplateResponse(
        "dashboard.html",
        {
            "request": request,
            "last_sync": describe_utc_time(last_sync),
            "balances": balances,
            "property_data": property_data,
            "asset_breakdown": asset_breakdown,
            "asset_class_breakdown": asset_class_breakdown,
            "monthly": monthly,
            "budget_snapshot": budget_snapshot,
            "savings_investments": savings_investments,
            "savings_investments_history": savings_investments_history,
            "recent_transactions": recent_transactions,
            "forecast": forecast,
            "forecast_accounts": forecast_accounts,
            "selected_forecast_account_id": str(selected_forecast_account_id or ""),
            "selected_forecast_account_name": selected_forecast_account_name,
            "net_worth_history": net_worth_history,
            "balance_change_snapshot": balance_change_snapshot,
            "market_index_changes": market_index_changes,
            "current_month": date(sel_year, sel_month, 1).strftime("%B %Y"),
            "selected_year": sel_year,
            "selected_month": sel_month,
            "selected_period": f"{sel_year:04d}-{sel_month:02d}",
            "nav": month_nav(sel_year, sel_month, "/", today=today, keep={
                "net_worth_window": net_worth_window if net_worth_window != "3m" else None,
                "change_window": change_window if change_window != "1d" else None,
            }),
            "net_worth_window": normalized_window,
            "net_worth_window_options": [
                ("1m", "1M"),
                ("3m", "3M"),
                ("6m", "6M"),
                ("1y", "1Y"),
                ("2y", "2Y"),
                ("all", "All"),
            ],
            "change_window": normalized_change_window,
            "change_window_options": [
                ("1d", "24H"),
                ("3d", "3D"),
                ("5d", "5D"),
                ("14d", "14D"),
            ],
        },
    )


@router.post("/dashboard/forecast-account")
async def set_dashboard_forecast_account(
    db: AsyncSession = Depends(get_db),
    account_id: str = Form(""),
    period: str = Form(""),
    net_worth_window: str = Form(""),
    change_window: str = Form(""),
):
    selected_id = None
    if account_id:
        try:
            selected_id = uuid.UUID(account_id)
        except ValueError:
            selected_id = None

        if selected_id:
            account = await db.get(Account, selected_id)
            if account is None or not account.is_active or not account.is_asset or not account.is_liquid:
                selected_id = None

    result = await db.execute(
        select(AppSettings).where(AppSettings.key == "dashboard_forecast_account_id")
    )
    setting = result.scalar_one_or_none()
    if setting:
        setting.value = str(selected_id) if selected_id else ""
    else:
        db.add(AppSettings(key="dashboard_forecast_account_id", value=str(selected_id) if selected_id else ""))
    await db.commit()
    # Back to the same view (UI-40). Only these keys, so nothing else is echoed.
    back = {k: v.strip() for k, v in (("period", period), ("net_worth_window", net_worth_window),
                                       ("change_window", change_window)) if v and v.strip()}
    return RedirectResponse(url="/" + ("?" + urlencode(back) if back else ""), status_code=303)


@router.get("/partials/monthly-drilldown", response_class=HTMLResponse)
async def monthly_drilldown_partial(
    request: Request,
    db: AsyncSession = Depends(get_db),
    year: int | None = Query(None, ge=1900, le=9999),
    month: int | None = Query(None, ge=1, le=12),
    metric: Literal[
        "income",
        "spending",
        "savings_investments",
        "investment_flows",
        "investment_contributions",
    ] = "income",
):
    today = local_today()
    target_year = year or today.year
    target_month = month or today.month

    calc_service = CalculationService(db)
    drilldown = await calc_service.get_monthly_metric_transactions(
        target_year,
        target_month,
        metric,
        respect_show_transactions=True,  # match the dashboard cards (C-1)
    )

    return templates.TemplateResponse(
        "reports/partials/drilldown.html",
        {
            "request": request,
            "drilldown": drilldown,
            "month_label": date(target_year, target_month, 1).strftime("%B %Y"),
        },
    )
