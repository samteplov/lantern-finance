"""Load every GET page and partial of the real app against a seeded database.

ROADMAP ENG-2. A template typo, a missing context key or a None in a total
crashes one page with a 500 and no unit test notices. This drives the real
`app.main.app` (middleware, login, session cookie) over a database seeded with
one of everything, and requires every page to render.

`test_every_get_route_is_covered` fails when a router gains a GET route that
is not in PAGES, so new pages join the smoke test (or get a stated exemption).

Every page runs on SQLite. With TEST_DATABASE_URL set (CI sets it) every page
also runs on Postgres, in a throwaway schema built by the real migration chain,
so Postgres-only SQL such as date_trunc and migration-seeded rows are covered.

Outbound network is blocked: yfinance and httpx raise. Pages must render when
Yahoo, TSP or Zillow are down, which is also what they meet in production
when a scrape fails.
"""
import asyncio
import os
import re
from datetime import date, timedelta

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import async_sessionmaker

from app.config import get_settings
from tests.seed_data import IDS, make_database, seed

SMOKE_PASSWORD = "smoke-test-password-not-a-placeholder"

TODAY = date.today()
YEAR, MONTH = TODAY.year, TODAY.month


def _url(template: str) -> str:
    return template.format(**{k: str(v) for k, v in IDS.items()},
                           year=YEAR, month=MONTH, today=TODAY.isoformat(),
                           due=(TODAY + timedelta(days=10)).isoformat())


# (route path as registered, concrete URL to request). One entry per GET route.
PAGES = [
    ("/", "/"),
    ("/partials/monthly-drilldown", "/partials/monthly-drilldown?year={year}&month={month}&metric=spending"),
    ("/transactions/", "/transactions/"),
    ("/transactions/new", "/transactions/new"),
    ("/transactions/{transaction_id}/edit", "/transactions/{txn_spend}/edit"),
    ("/transactions/{transaction_id}/row", "/transactions/{txn_spend}/row"),
    ("/accounts/", "/accounts/"),
    ("/accounts/new/manual", "/accounts/new/manual"),
    ("/accounts/{account_id}", "/accounts/{checking}"),
    ("/accounts/{account_id}/edit", "/accounts/{checking}/edit"),
    ("/accounts/{account_id}/delete", "/accounts/{checking}/delete"),
    ("/accounts/{account_id}/merge", "/accounts/{old_card}/merge?target_account_id={credit}"),
    ("/reports/", "/reports/"),
    ("/reports/annual", "/reports/annual?year={year}"),
    ("/reports/annual/drilldown", "/reports/annual/drilldown?year={year}&metric=spending"),
    ("/reports/drilldown", "/reports/drilldown?year={year}&month={month}&metric=spending"),
    ("/reports/monthly-comparison", "/reports/monthly-comparison"),
    ("/reports/monthly-comparison/drilldown",
     "/reports/monthly-comparison/drilldown?year={year}&month={month}&section=spending"),
    ("/reports/net-worth", "/reports/net-worth"),
    ("/reports/export/transactions", "/reports/export/transactions"),
    ("/settings/", "/settings/"),
    ("/settings/export", "/settings/export"),
    ("/settings/simplefin/setup", "/settings/simplefin/setup"),
    ("/categories/", "/categories/"),
    ("/categories/new", "/categories/new"),
    ("/categories/{category_id}/edit", "/categories/{groceries}/edit"),
    ("/categories/{category_id}/rules", "/categories/{groceries}/rules"),
    ("/categories/{category_id}/rules/{rule_id}/edit", "/categories/{groceries}/rules/{rule}/edit"),
    ("/categories/{category_id}/delete", "/categories/{groceries}/delete"),
    ("/categories/rules/preview", "/categories/rules/preview?pattern=market&match_type=contains&category_id={groceries}"),
    ("/categories/rules/new", "/categories/rules/new?txn={txn_spend}"),
    ("/properties/", "/properties/"),
    ("/properties/new", "/properties/new"),
    ("/properties/rental-categories", "/properties/rental-categories"),
    ("/properties/{property_id}", "/properties/{property}"),
    ("/properties/{property_id}/edit", "/properties/{property}/edit"),
    ("/properties/{property_id}/receipts/{receipt_id}", "/properties/{property}/receipts/{receipt}"),
    ("/holdings/account/{account_id}", "/holdings/account/{brokerage}"),
    ("/holdings/account/{account_id}/new", "/holdings/account/{brokerage}/new"),
    ("/holdings/{holding_id}/edit", "/holdings/{holding_stock}/edit"),
    ("/investments/", "/investments/"),
    ("/investments/flows/drilldown", "/investments/flows/drilldown?account_id={tsp}&flow=contribution"),
    ("/budgets/", "/budgets/"),
    ("/payments/", "/payments/"),
    ("/payments/{account_id}/estimated-drilldown", "/payments/{credit}/estimated-drilldown?due_date={due}"),
    ("/plan/", "/plan/"),
    ("/forecast", "/forecast"),
    ("/forecast/events/{event_id}/edit", "/forecast/events/{forecast_event}/edit?days=30"),
    ("/military-career/", "/military-career/"),
    ("/military-career/baseline", "/military-career/baseline"),
    ("/military-career/saved", "/military-career/saved"),
    ("/military-career/saved/{comparison_id}", "/military-career/saved/{comparison}"),
]

# Pages whose queries use Postgres-only SQL (func.date_trunc in app/services/calc/ and
# investments.py). They run in the Postgres pass only.
POSTGRES_ONLY = {"/", "/investments/", "/reports/monthly-comparison"}

# GET routes deliberately left out, with the reason.
EXEMPT = {
    "/login": "redirects once signed in; test_login_page_renders_when_signed_out covers it",
    "/health": "needs Postgres and Redis; covered by the deploy checks",
    "/health/jobs": "reads the app's own engine, like /health; tests/test_job_health.py covers it",
    "/reports/monthly": "redirects to /reports (UI-28); test_ui28_old_monthly_report_redirects covers it",
    "/favicon.ico": "a static icon, not a page; tests/test_favicon.py covers it",
}


@pytest.fixture(scope="module")
def smoke_app():
    """The real app, configured with auth on and a non-placeholder secret."""
    saved = {key: os.environ.get(key) for key in ("SECRET_KEY", "AUTH_ENABLED", "AUTH_PASSWORD")}
    os.environ["SECRET_KEY"] = "smoke-test-secret-key-0123456789abcdef"
    os.environ["AUTH_ENABLED"] = "true"
    os.environ["AUTH_PASSWORD"] = SMOKE_PASSWORD
    get_settings.cache_clear()
    from app.main import app

    try:
        yield app
    finally:
        for key, value in saved.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        get_settings.cache_clear()


@pytest.fixture(scope="module", params=["sqlite", "postgres"])
def client(request, smoke_app, tmp_path_factory):
    backend = request.param
    from app.database import get_db
    from app.rate_limit import limiter

    engine, cleanup = make_database(backend, tmp_path_factory.mktemp("smoke"))
    asyncio.run(seed(engine, backend, TODAY))

    session_maker = async_sessionmaker(engine, expire_on_commit=False)

    async def override_db():
        async with session_maker() as session:
            yield session

    smoke_app.dependency_overrides[get_db] = override_db
    limiter_was_enabled = limiter.enabled
    limiter.enabled = False  # its storage is Redis, which tests don't have
    patch = pytest.MonkeyPatch()

    def no_network(*args, **kwargs):
        raise httpx.ConnectError("network disabled in the smoke test")

    patch.setattr(httpx.AsyncClient, "send", no_network)
    import yfinance
    patch.setattr(yfinance, "Ticker", no_network)

    # Not `with TestClient(...)`: that runs lifespan, which waits for the real database.
    # https: the session cookie is Secure.
    test_client = TestClient(smoke_app, base_url="https://testserver")
    test_client.backend = backend
    response = test_client.post("/login", data={"username": get_settings().auth_username,
                                                "password": SMOKE_PASSWORD, "next": "/"},
                                headers={"Origin": "https://testserver"}, follow_redirects=False)
    assert response.status_code == 303, response.text
    try:
        yield test_client
    finally:
        patch.undo()
        limiter.enabled = limiter_was_enabled
        smoke_app.dependency_overrides.pop(get_db, None)
        cleanup()


@pytest.mark.parametrize("route,template", PAGES, ids=[route for route, _ in PAGES])
def test_page_renders(client, route, template):
    if client.backend == "sqlite" and route in POSTGRES_ONLY:
        pytest.skip("uses Postgres-only SQL; runs in the Postgres pass")
    response = client.get(_url(template), follow_redirects=False)
    assert response.status_code == 200, f"{route}: {response.status_code}\n{response.text[:2000]}"
    body = response.text
    if "text/html" in response.headers.get("content-type", ""):
        # Jinja renders an undefined attribute as empty, but a leaked repr or a
        # raw None in a money cell means a missing value reached the template.
        assert "Traceback" not in body
        assert not re.search(r"\$\s*None\b|\bNaN\b|\$\s*nan\b", body), f"{route} renders a missing value"


def test_pages_require_login(client):
    """Without a session cookie a page redirects to /login instead of rendering."""
    anonymous = TestClient(client.app, base_url="https://testserver")
    response = anonymous.get("/reports/annual", follow_redirects=False)
    assert response.status_code == 302
    assert response.headers["location"].startswith("/login")


def test_login_page_renders_when_signed_out(client):
    anonymous = TestClient(client.app, base_url="https://testserver")
    response = anonymous.get("/login")
    assert response.status_code == 200
    assert 'name="password"' in response.text


def test_every_get_route_is_covered(smoke_app):
    # The OpenAPI schema, not app.routes: FastAPI 0.141 keeps included routers
    # nested, so app.routes lists only the app's own routes. No route sets
    # include_in_schema=False; one that did would need adding here by hand.
    registered = {
        path for path, methods in smoke_app.openapi()["paths"].items() if "get" in methods
    }
    covered = {route for route, _ in PAGES} | set(EXEMPT)
    missing, stale = registered - covered, covered - registered
    assert not missing, f"add these GET routes to PAGES (or EXEMPT with a reason): {sorted(missing)}"
    assert not stale, f"PAGES names routes that no longer exist: {sorted(stale)}"
