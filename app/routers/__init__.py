from app.routers.dashboard import router as dashboard_router
from app.routers.transactions import router as transactions_router
from app.routers.accounts import router as accounts_router
from app.routers.reports import router as reports_router
from app.routers.settings import router as settings_router
from app.routers.categories import router as categories_router
from app.routers.properties import router as properties_router
from app.routers.holdings import router as holdings_router
from app.routers.investments import router as investments_router
from app.routers.budgets import router as budgets_router
from app.routers.payments import router as payments_router
from app.routers.plan import router as plan_router
from app.routers.forecast import router as forecast_router
from app.routers.auth import router as auth_router
from app.routers.military_career import router as military_career_router

__all__ = [
    "dashboard_router",
    "transactions_router",
    "accounts_router",
    "reports_router",
    "settings_router",
    "categories_router",
    "properties_router",
    "holdings_router",
    "investments_router",
    "budgets_router",
    "payments_router",
    "plan_router",
    "forecast_router",
    "auth_router",
    "military_career_router",
]
