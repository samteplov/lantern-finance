"""Listing and payment links are restricted (ROADMAP B-9).

- The listing fetch went to any URL and followed any redirect, so a listing
  URL could make the server request internal hosts (http://redis:6379,
  http://docker-socket-proxy:2375). It now fetches only zillow.com/redfin.com
  and checks every redirect hop.
- payment_url and zillow_url were stored and rendered as <a href> unchecked,
  so javascript: links were clickable. New values must be http(s), and
  stored values that aren't render no link.
"""
from decimal import Decimal

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.database import Base, get_db
from app.links import MAX_LINK_LENGTH, clean_link, safe_href
from app.models import Account, AccountType, Property, PropertyValueHistory
from app.routers import accounts as accounts_router
from app.routers import properties as properties_router
from app.services import property_valuation
from app.services.property_valuation import (
    UNSUPPORTED_LISTING_URL,
    PropertyValuationService,
    is_listing_url,
    listing_site,
)
from app.template_utils import Jinja2Templates

ZILLOW = "https://www.zillow.com/homedetails/1-Main/123_zpid/"


# ---------------------------------------------------------------- which URLs

@pytest.mark.parametrize("url", [
    ZILLOW, "https://zillow.com/x", "http://www.redfin.com/VA/home/1", "https://WWW.ZILLOW.COM/x",
    "https://www.zillow.com:443/x", "  https://www.redfin.com/x  ", "https://www.zillow.com./x",
])
def test_listing_urls_allowed(url):
    assert is_listing_url(url)


@pytest.mark.parametrize("url", [
    None, "", "https://example.com/home", "http://redis:6379/", "http://docker-socket-proxy:2375/containers/json",
    "http://127.0.0.1/", "http://169.254.169.254/latest/meta-data/", "https://evilzillow.com/x",
    "https://zillow.com.evil.example/x", "https://user:pw@www.zillow.com/x", "https://www.zillow.com:8443/x",
    "ftp://www.zillow.com/x", "file:///etc/passwd", "javascript:alert(1)", "https://www.zillow.com:notaport/x",
    "zillow.com/homedetails/1",
])
def test_other_urls_refused(url):
    assert not is_listing_url(url)


@pytest.mark.parametrize("url, site", [
    (ZILLOW, "zillow.com"), ("http://www.redfin.com/VA/home/1", "redfin.com"),
    # Picked by host: the other site's name elsewhere in the URL doesn't count.
    ("https://www.zillow.com/homedetails/1/?ref=redfin.com", "zillow.com"),
    ("https://www.redfin.com/VA/home/1?from=zillow.com", "redfin.com"),
    ("https://redfin.com.evil.example/x", None), ("https://example.com/zillow.com/x", None),
])
def test_listing_site_is_read_from_the_host(url, site):
    assert listing_site(url) == site


async def test_fetch_estimate_picks_the_parser_by_host(monkeypatch):
    service = PropertyValuationService(db=None)
    called = []

    async def zillow(url):
        called.append("zillow")
        return {"value": 1}

    async def redfin(url):
        called.append("redfin")
        return {"value": 2}

    monkeypatch.setattr(service, "fetch_zillow_estimate", zillow)
    monkeypatch.setattr(service, "fetch_redfin_estimate", redfin)
    # "redfin.com" in a Zillow URL's query used to send it to the Redfin parser.
    assert await service.fetch_estimate("https://www.zillow.com/homedetails/1/?ref=redfin.com") == {"value": 1}
    assert called == ["zillow"]


# ---------------------------------------------------------------- the fetch itself

@pytest.fixture
def transport(monkeypatch):
    """Route the service's httpx client through a handler; records requested URLs."""
    state = {"requests": [], "handler": None}
    real_client = httpx.AsyncClient

    def factory(**kwargs):
        assert kwargs.get("follow_redirects") is False

        def handle(request):
            state["requests"].append(str(request.url))
            return state["handler"](request)

        return real_client(transport=httpx.MockTransport(handle), **kwargs)

    monkeypatch.setattr(property_valuation.httpx, "AsyncClient", factory)
    return state


async def fetch(url):
    return await PropertyValuationService(db=None)._fetch_with_headers(url)


async def test_listing_page_is_fetched(transport):
    transport["handler"] = lambda request: httpx.Response(200, text="page")
    assert await fetch(ZILLOW) == "page"
    assert transport["requests"] == [ZILLOW]


async def test_non_listing_url_is_never_requested(transport):
    transport["handler"] = lambda request: httpx.Response(200, text="secret")
    assert await fetch("http://redis:6379/") is None
    assert transport["requests"] == []


async def test_redirect_to_an_internal_host_is_not_followed(transport):
    transport["handler"] = lambda request: httpx.Response(302, headers={"location": "http://docker-socket-proxy:2375/info"})
    assert await fetch(ZILLOW) is None
    assert transport["requests"] == [ZILLOW]


async def test_redirect_within_the_site_is_followed(transport):
    def handler(request):
        if request.url.path == "/homedetails/1-Main/123_zpid/":
            return httpx.Response(301, headers={"location": "/homedetails/moved/123_zpid/"})
        return httpx.Response(200, text="moved page")

    transport["handler"] = handler
    assert await fetch(ZILLOW) == "moved page"
    assert transport["requests"] == [ZILLOW, "https://www.zillow.com/homedetails/moved/123_zpid/"]


async def test_redirect_loop_stops(transport):
    transport["handler"] = lambda request: httpx.Response(302, headers={"location": ZILLOW})
    assert await fetch(ZILLOW) is None
    assert len(transport["requests"]) == property_valuation.MAX_LISTING_REDIRECTS + 1


async def test_http_errors_still_return_none(transport):
    transport["handler"] = lambda request: httpx.Response(403, text="blocked")
    assert await fetch(ZILLOW) is None


# ---------------------------------------------------------------- refresh with a stored non-listing URL

@pytest.fixture
async def db(tmp_path):
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path}/links.db")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    async with async_sessionmaker(engine, expire_on_commit=False)() as session:
        yield session
    await engine.dispose()


def client_for(db, router):
    app = FastAPI()
    app.include_router(router)

    async def override():
        yield db

    app.dependency_overrides[get_db] = override
    return TestClient(app)


async def add_property(db, url):
    prop = Property(name="Home", address="1 Main", city="Town", state="NY", zip_code="10000",
                    zillow_url=url, current_value=Decimal("500000.00"))
    db.add(prop)
    await db.commit()
    return prop


async def test_stored_internal_url_is_kept_but_not_fetched(db, transport):
    """Existing data stays as it is; refresh explains instead of fetching."""
    transport["handler"] = lambda request: httpx.Response(200, text="should not be fetched")
    prop = await add_property(db, "http://redis:6379/")
    response = client_for(db, properties_router.router).post(f"/properties/{prop.id}/refresh-value")
    assert UNSUPPORTED_LISTING_URL in response.text
    assert transport["requests"] == []
    await db.refresh(prop)
    assert prop.zillow_url == "http://redis:6379/"
    assert prop.current_value == Decimal("500000.00")
    assert await db.scalar(select(func.count()).select_from(PropertyValueHistory)) == 0


# ---------------------------------------------------------------- link validation

@pytest.mark.parametrize("value, expected", [
    ("https://pay.example.com/bill", "https://pay.example.com/bill"),
    ("  http://bank.example/pay  ", "http://bank.example/pay"),
    ("HTTPS://Bank.Example/Pay", "HTTPS://Bank.Example/Pay"),
    ("javascript:alert(1)", ""), ("JavaScript:alert(1)", ""), (" javascript:alert(1)", ""),
    ("data:text/html,<script>alert(1)</script>", ""), ("vbscript:x", ""), ("//evil.example/x", ""),
    ("https:///nohost", ""), ("/accounts", ""), ("", ""), (None, ""), ("http://[::1", ""),
])
def test_safe_href(value, expected):
    assert safe_href(value) == expected


def test_clean_link():
    assert clean_link("", "Payment URL") is None
    assert clean_link("   ", "Payment URL") is None
    assert clean_link(None, "Payment URL") is None
    assert clean_link(" https://x.example/a ", "Payment URL") == "https://x.example/a"
    with pytest.raises(ValueError, match="Payment URL must start with https://"):
        clean_link("javascript:alert(1)", "Payment URL")
    with pytest.raises(ValueError, match="characters or fewer"):
        clean_link("https://x.example/" + "a" * MAX_LINK_LENGTH, "Payment URL")


PROPERTY_FORM = {"name": "Home", "address": "1 Main", "city": "Town", "state": "NY", "zip_code": "10000"}


async def test_property_create_rejects_a_script_link(db):
    response = client_for(db, properties_router.router).post(
        "/properties/", data={**PROPERTY_FORM, "zillow_url": "javascript:alert(1)"})
    assert response.status_code == 400
    assert "Listing URL must start with https://" in response.text
    assert await db.scalar(select(func.count()).select_from(Property)) == 0


async def test_property_create_and_update_accept_links_and_blank(db):
    client = client_for(db, properties_router.router)
    response = client.post("/properties/", data={**PROPERTY_FORM, "zillow_url": "https://example.com/my-listing",
                                                 "current_value": "1"})
    assert response.status_code == 200
    prop = (await db.execute(select(Property))).scalar_one()
    assert prop.zillow_url == "https://example.com/my-listing"

    response = client.put(f"/properties/{prop.id}", data={**PROPERTY_FORM, "zillow_url": "javascript:alert(1)",
                                                          "current_value": "1"})
    assert response.status_code == 400
    await db.refresh(prop)
    assert prop.zillow_url == "https://example.com/my-listing"

    response = client.put(f"/properties/{prop.id}", data={**PROPERTY_FORM, "zillow_url": "", "current_value": "1"})
    assert response.status_code == 200
    await db.refresh(prop)
    assert prop.zillow_url is None


ACCOUNT_FORM = {"name": "Card", "account_type": "credit_card", "asset_class": "other"}


async def test_manual_account_rejects_a_script_payment_link(db):
    response = client_for(db, accounts_router.router).post(
        "/accounts/manual", data={**ACCOUNT_FORM, "payment_url": "javascript:alert(1)"})
    assert response.status_code == 400
    assert "Payment URL must start with https://" in response.text
    assert await db.scalar(select(func.count()).select_from(Account)) == 0


async def test_account_payment_link_create_and_update(db):
    client = client_for(db, accounts_router.router)
    response = client.post("/accounts/manual", data={**ACCOUNT_FORM, "payment_url": " https://pay.example/card "})
    assert response.status_code == 200
    account = (await db.execute(select(Account))).scalar_one()
    assert account.payment_url == "https://pay.example/card"

    response = client.put(f"/accounts/{account.id}", data={**ACCOUNT_FORM, "payment_url": "data:text/html,x"})
    assert response.status_code == 400
    await db.refresh(account)
    assert account.payment_url == "https://pay.example/card"

    response = client.put(f"/accounts/{account.id}", data={**ACCOUNT_FORM, "payment_url": ""})
    assert response.status_code == 200
    await db.refresh(account)
    assert account.payment_url is None


# ---------------------------------------------------------------- rendering stored links

TEMPLATES = Jinja2Templates(directory="app/templates")


def test_filter_is_registered():
    env = TEMPLATES.env
    assert env.from_string("{{ u|safe_href }}").render(u="javascript:alert(1)") == ""
    assert env.from_string("{{ u|safe_href }}").render(u="https://x.example/?a=1&b=2") == "https://x.example/?a=1&amp;b=2"


@pytest.mark.parametrize("template", [
    "app/templates/payments/index.html", "app/templates/properties/index.html", "app/templates/properties/detail.html",
])
def test_user_links_go_through_safe_href(template):
    """Guard: every href built from payment_url or zillow_url uses the filter."""
    import re
    from pathlib import Path

    text = Path(template).read_text()
    hrefs = re.findall(r'href="\{\{\s*([^}]*(?:payment_url|zillow_url)[^}]*)\}\}"', text)
    assert hrefs
    assert all("|safe_href" in expr for expr in hrefs), hrefs


async def test_stored_script_link_renders_no_link(db):
    """A javascript: link saved before this fix is no longer clickable."""
    prop = await add_property(db, "javascript:alert(document.cookie)")
    response = client_for(db, properties_router.router).get(f"/properties/{prop.id}")
    assert response.status_code == 200
    assert "javascript:alert" not in response.text
    assert "View Listing" not in response.text
    assert "Refresh from Zillow/Redfin" in response.text  # the stored URL is still there to fix


async def test_stored_script_payment_link_renders_no_link(db):
    db.add(Account(name="Card", account_type=AccountType.CREDIT_CARD, is_asset=False, is_active=True,
                   payment_url="javascript:alert(1)", payment_due_day=1))
    await db.commit()
    from app.routers import payments as payments_router

    response = client_for(db, payments_router.router).get("/payments")
    assert response.status_code == 200
    assert "javascript:alert" not in response.text
