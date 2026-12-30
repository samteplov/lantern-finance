from typing import Literal

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import HTMLResponse
from app.template_utils import Jinja2Templates
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.services.investments import InvestmentAnalyticsService

router = APIRouter(prefix="/investments")
templates = Jinja2Templates(directory="app/templates")


@router.get("/", response_class=HTMLResponse)
async def investments_index(
    request: Request,
    db: AsyncSession = Depends(get_db),
    retirement_filter: str = Query("all"),
    performance_window: str = Query("7d"),
    account_performance_window: str = Query("6m"),
):
    service = InvestmentAnalyticsService(db)
    page_data = await service.get_page_data(
        retirement_filter=retirement_filter,
        performance_window=performance_window,
        account_performance_window=account_performance_window,
    )
    return templates.TemplateResponse(
        "investments/index.html",
        {
            "request": request,
            **page_data,
        },
    )


@router.get("/flows/drilldown", response_class=HTMLResponse)
async def investment_flow_drilldown(
    request: Request,
    db: AsyncSession = Depends(get_db),
    account_id: str = Query(...),
    window: str = Query("6m"),
    flow: Literal["contribution", "withdrawal"] = Query(...),
):
    service = InvestmentAnalyticsService(db)
    try:
        drilldown = await service.get_account_flow_drilldown(
            account_id=account_id,
            window=window,
            flow=flow,
        )
    except ValueError as exc:
        return HTMLResponse(str(exc), status_code=400)
    except LookupError as exc:
        return HTMLResponse(str(exc), status_code=404)

    return templates.TemplateResponse(
        "investments/partials/account_flow_drilldown.html",
        {
            "request": request,
            "drilldown": drilldown,
        },
    )
