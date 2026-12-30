from types import SimpleNamespace

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.flash import flash
from app.services.planning import PlanningService
from app.template_utils import Jinja2Templates

router = APIRouter(prefix="/plan")
templates = Jinja2Templates(directory="app/templates")


@router.get("/", response_class=HTMLResponse)
async def plan_index(
    request: Request,
    db: AsyncSession = Depends(get_db),
):
    planning = PlanningService(db)
    settings = await planning.get_or_create_plan_settings()
    projection = await planning.build_projection(settings)
    return templates.TemplateResponse(
        "plan/index.html",
        {
            "request": request,
            "settings": settings,
            "projection": projection,
        },
    )


@router.post("/", response_class=HTMLResponse)
async def update_plan(
    request: Request,
    db: AsyncSession = Depends(get_db),
    name: str = Form("Default Plan"),
    projection_years: str = Form("10"),
    cash_return_rate: str = Form("4"),
    taxable_return_rate: str = Form("7"),
    retirement_return_rate: str = Form("7"),
    real_estate_return_rate: str = Form("3"),
    liability_interest_rate: str = Form("5"),
    monthly_cash_contribution: str = Form("0"),
    monthly_taxable_contribution: str = Form("0"),
    monthly_retirement_contribution: str = Form("0"),
    monthly_employer_match: str = Form("0"),
    monthly_real_estate_contribution: str = Form("0"),
    monthly_liability_payment: str = Form("0"),
    mortgage_interest_rate: str | None = Form(None),
    monthly_mortgage_payment: str | None = Form(None),
):
    planning = PlanningService(db)
    settings = await planning.get_or_create_plan_settings()
    submitted = {
        "name": name,
        "projection_years": projection_years,
        "cash_return_rate": cash_return_rate,
        "taxable_return_rate": taxable_return_rate,
        "retirement_return_rate": retirement_return_rate,
        "real_estate_return_rate": real_estate_return_rate,
        "liability_interest_rate": liability_interest_rate,
        "monthly_cash_contribution": monthly_cash_contribution,
        "monthly_taxable_contribution": monthly_taxable_contribution,
        "monthly_retirement_contribution": monthly_retirement_contribution,
        "monthly_employer_match": monthly_employer_match,
        "monthly_real_estate_contribution": monthly_real_estate_contribution,
        "monthly_liability_payment": monthly_liability_payment,
        "mortgage_interest_rate": mortgage_interest_rate,
        "monthly_mortgage_payment": monthly_mortgage_payment,
    }
    try:
        await planning.update_plan_settings(settings, submitted)
    except ValueError as exc:
        projection = await planning.build_projection(settings)
        # The form shows what was typed (it used to come back with the saved
        # values, losing every edit); the chart still projects the saved plan.
        shown = SimpleNamespace(**{attr.key: getattr(settings, attr.key)
                                   for attr in settings.__mapper__.column_attrs})
        for field, value in submitted.items():
            if value is not None:
                setattr(shown, field, value)
        return templates.TemplateResponse(
            "plan/index.html",
            {
                "request": request,
                "settings": shown,
                "projection": projection,
                "error": str(exc),
            },
            status_code=400,
        )

    flash(request, "Plan saved.")
    return RedirectResponse(url="/plan", status_code=303)
