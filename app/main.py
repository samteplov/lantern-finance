import logging
import re
from contextlib import asynccontextmanager
from urllib.parse import urlparse
import redis.asyncio as redis_asyncio
from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, PlainTextResponse, RedirectResponse
from app.timing import RequestTimingMiddleware
from app import brand
from app.version import __version__
from app.services.job_status import health_payload, load_statuses
from app.static_files import STATIC_DIR, VersionedStaticFiles
from slowapi import _rate_limit_exceeded_handler
from slowapi.errors import RateLimitExceeded
from slowapi.middleware import SlowAPIMiddleware
from sqlalchemy import text
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.middleware.sessions import SessionMiddleware

from app.flash import FlashMiddleware
from app.logging_config import configure_logging
from app.rate_limit import limiter
from app.routers.rental_details import MAX_RECEIPT_BYTES
from app.routers.settings import MAX_IMPORT_FILE_SIZE
from app.routers.settings import templates as settings_templates
from app.security_headers import SecurityHeadersMiddleware
from app.upload_limits import MULTIPART_OVERHEAD, UploadLimit, UploadSizeLimitMiddleware
from app.routers import (
    auth_router,
    dashboard_router,
    transactions_router,
    accounts_router,
    reports_router,
    settings_router,
    categories_router,
    properties_router,
    holdings_router,
    investments_router,
    budgets_router,
    payments_router,
    plan_router,
    forecast_router,
    military_career_router,
)
from app.auth import build_login_redirect_path, session_is_valid
from app.config import get_settings, validate_settings
from app.app_timezone import load_app_timezone
from app.database import async_session_maker, db_startup_retry, wait_for_db
from app.services.categorizer import seed_default_categories


@db_startup_retry
async def _seed_default_categories_with_retry():
    # Fresh session per retry attempt - reusing one across attempts would
    # reuse a connection that may already be broken from the failed try.
    async with async_session_maker() as db:
        await seed_default_categories(db)


@asynccontextmanager
async def lifespan(app: FastAPI):
    await wait_for_db()
    await _seed_default_categories_with_retry()
    async with async_session_maker() as db:
        await load_app_timezone(db)
    yield


app = FastAPI(
    title=brand.APP_NAME,
    description="Personal Finance & Net Worth Tracker",
    version=__version__,
    lifespan=lifespan,
)

settings = get_settings()
# Configure logging first so validate_settings' warnings are formatted.
configure_logging(settings.log_level)
validate_settings(settings)


class AuthRequiredMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next):
        if not settings.auth_enabled:
            return await call_next(request)

        path = request.url.path
        public_paths = ("/login", "/health", "/static", "/favicon.ico")
        if any(path == public or path.startswith(f"{public}/") for public in public_paths):
            return await call_next(request)

        if session_is_valid(request.session, get_settings()):
            return await call_next(request)
        # Logged in with credentials that have since changed: sign out (B-12).
        request.session.clear()

        # Keep the query string, so a bookmark such as /budgets/?period=2026-10
        # lands on that period after login.
        login_path = build_login_redirect_path(
            f"{path}?{request.url.query}" if request.url.query else path)
        if request.headers.get("HX-Request"):
            return HTMLResponse(
                "",
                status_code=401,
                headers={"HX-Redirect": login_path},
            )
        return RedirectResponse(url=login_path, status_code=302)


class CSRFOriginCheckMiddleware(BaseHTTPMiddleware):
    UNSAFE_METHODS = {"POST", "PUT", "PATCH", "DELETE"}

    async def dispatch(self, request: Request, call_next):
        if request.method not in self.UNSAFE_METHODS:
            return await call_next(request)

        host = request.headers.get("host", "")
        source = request.headers.get("origin") or request.headers.get("referer")
        source_host = urlparse(source).netloc if source else ""

        # PUBLIC_HOSTS: the names browsers use, for proxies that don't pass Host on.
        if not source_host or (source_host != host and source_host.lower() not in settings.public_host_set):
            return HTMLResponse("Forbidden: cross-origin request blocked", status_code=403)

        return await call_next(request)


app.state.limiter = limiter
app.add_exception_handler(RateLimitExceeded, _rate_limit_exceeded_handler)
app.add_middleware(SlowAPIMiddleware)
app.add_middleware(AuthRequiredMiddleware)
app.add_middleware(
    SessionMiddleware,
    secret_key=settings.secret_key,
    max_age=settings.session_max_age_days * 24 * 60 * 60,
    https_only=True,
    same_site="lax",
)
# One-time success messages in a cookie of their own (UI-14).
app.add_middleware(FlashMiddleware, secret_key=settings.secret_key, https_only=True)
app.add_middleware(CSRFOriginCheckMiddleware)


# Every other request body (all form posts, the login form included). The
# login form is public, and Starlette writes any file part to a temp file
# before the route runs, so a large upload to /login could fill the disk
# without signing in. The largest real form, a bulk edit of 1000 rows, is
# about 40 KB.
MAX_FORM_BYTES = 1024 * 1024


def _form_too_large():
    return PlainTextResponse("This request is too large.", status_code=413)


def _import_too_large():
    # Same partial and status the import route returns for an oversized CSV.
    html = settings_templates.get_template("settings/partials/import_history_error.html").render(
        error="CSV file is too large (max 5 MB)."
    )
    return HTMLResponse(html)


def _receipt_too_large():
    # Same response as the route's own HTTPException(413).
    return JSONResponse({"detail": "PDF receipts must be 10 MB or smaller"}, status_code=413)


# ENG-10: inside only the upload limit (which must stay outermost) and the
# security headers, so each request's time includes every other middleware.
app.add_middleware(RequestTimingMiddleware)

# Outside every middleware that answers on its own (CSRF, auth, upload limit
# excepted), so refusals and redirects carry the headers too.
app.add_middleware(SecurityHeadersMiddleware)

# Added last, so it is the outermost middleware: an oversized upload is refused
# before anything reads its body (ROADMAP B-11).
app.add_middleware(UploadSizeLimitMiddleware, limits=[
    UploadLimit("POST", re.compile(r"/settings/import-history"),
                MAX_IMPORT_FILE_SIZE + MULTIPART_OVERHEAD, _import_too_large),
    UploadLimit("POST", re.compile(r"/properties/[^/]+/transactions/[^/]+/receipts"),
                MAX_RECEIPT_BYTES + MULTIPART_OVERHEAD, _receipt_too_large),
    # The first matching rule applies, so these defaults come last.
    # DOTALL: a decoded path may hold a newline, which "." alone doesn't match.
    *[UploadLimit(method, re.compile(r".*", re.DOTALL), MAX_FORM_BYTES, _form_too_large)
      for method in ("POST", "PUT", "PATCH", "DELETE")],
])

# Mount static files
app.mount("/static", VersionedStaticFiles(directory="app/static"), name="static")

# Include routers
app.include_router(auth_router)
app.include_router(dashboard_router)
app.include_router(transactions_router)
app.include_router(accounts_router)
app.include_router(reports_router)
app.include_router(settings_router)
app.include_router(categories_router)
app.include_router(properties_router)
app.include_router(holdings_router)
app.include_router(investments_router)
app.include_router(budgets_router)
app.include_router(payments_router)
app.include_router(plan_router)
app.include_router(forecast_router)
app.include_router(military_career_router)


logger = logging.getLogger(__name__)


@app.get("/favicon.ico")
async def favicon():
    """For clients that ask for /favicon.ico directly (bookmark managers, some
    browsers); pages link the SVG/PNG in partials/favicon.html. Public: it's in
    AuthRequiredMiddleware's allowlist."""
    return FileResponse(STATIC_DIR / "favicon.ico", media_type="image/x-icon",
                        headers={"Cache-Control": "public, max-age=86400"})


@app.get("/health")
async def health_check():
    try:
        async with async_session_maker() as db:
            await db.execute(text("SELECT 1"))
    except Exception:
        logger.exception("Health check: database unavailable")
        return JSONResponse({"status": "unhealthy", "detail": "database unavailable"}, status_code=503)

    try:
        redis_client = redis_asyncio.from_url(settings.redis_url)
        try:
            await redis_client.ping()
        finally:
            await redis_client.aclose()
    except Exception:
        logger.exception("Health check: redis unavailable")
        return JSONResponse({"status": "unhealthy", "detail": "redis unavailable"}, status_code=503)

    return {"status": "healthy"}


@app.get("/health/jobs")
async def health_jobs():
    """ENG-5: 503 when a background job hasn't succeeded within its limit
    (about twice how often it runs), or the scheduler has stopped checking.
    Public like /health, for Uptime Kuma; ages only, never error text."""
    try:
        async with async_session_maker() as db:
            healthy, payload = health_payload(await load_statuses(db))
    except Exception:
        logger.exception("Job health check: database unavailable")
        return JSONResponse({"status": "unhealthy", "detail": "database unavailable"}, status_code=503)
    return JSONResponse(payload, status_code=200 if healthy else 503)
