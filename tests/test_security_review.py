"""Fixes from the security review of 12-31: inputs that were a 500 on Postgres
(SQLite stores over-long text, so most only fail in the Postgres pass),
unchecked colours, response headers and the login timing."""
import pytest

from app.colors import FALLBACK_COLOR, clean_color, safe_color
from tests.seed_data import IDS
from tests.test_page_smoke import client, smoke_app  # noqa: F401

ORIGIN = {"Origin": "https://testserver"}


def post(client, url, data, method="POST"):  # noqa: F811
    return client.request(method, url, headers=ORIGIN, data=data, follow_redirects=False)


# ------------------------------------------------------------------ headers

@pytest.mark.parametrize("path", ["/accounts/", "/login", "/health", "/static/favicon.svg"])
def test_every_response_refuses_framing_and_sniffing(client, path):  # noqa: F811
    response = client.get(path, follow_redirects=False)
    assert response.headers["x-frame-options"] == "DENY"
    assert response.headers["content-security-policy"] == "frame-ancestors 'none'"
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["referrer-policy"] == "same-origin"


# ------------------------------------------------------------------ login

def test_password_is_checked_even_for_a_wrong_username(smoke_app, monkeypatch):  # noqa: F811
    """Skipping the slow check for a wrong username revealed the right one."""
    from fastapi.testclient import TestClient
    import app.routers.auth as auth_router

    from app.rate_limit import limiter
    monkeypatch.setattr(limiter, "enabled", False)   # its storage is Redis
    calls = []
    monkeypatch.setattr(auth_router, "verify_password", lambda pw, conf: calls.append(pw) or False)
    anonymous = TestClient(smoke_app, base_url="https://testserver")
    response = anonymous.post("/login", headers=ORIGIN, follow_redirects=False,
                              data={"username": "not-the-user", "password": "guess", "next": "/"})
    assert response.status_code != 303
    assert calls == ["guess"]


# ------------------------------------------------------------------ colours

def test_category_colour_must_be_hex(client):  # noqa: F811
    response = post(client, "/categories/", {"name": "Styled", "color": "red;background:url(https://x/)"})
    assert response.status_code == 400
    assert "hex colour" in response.text
    assert post(client, "/categories/", {"name": "Plain", "color": "#12aB9f"}).status_code == 200


def test_clean_color_and_length_problem_return_values_not_exceptions():
    """The routes answer with these messages directly: no exception text in a
    response (CodeQL py/stack-trace-exposure)."""
    from app.models import Category
    from app.text import length_problem

    assert clean_color(" #12aB9f ") == "#12aB9f"
    assert clean_color("red;x") is None and clean_color(None) is None
    assert length_problem("x" * 100, Category.name, "Name") is None
    assert length_problem("x" * 101, Category.name, "Name") == "Name must be 100 characters or fewer."


def test_safe_color_replaces_stored_non_hex_values():
    assert safe_color("#5b8fd6") == "#5b8fd6"
    for bad in ("red;background:url(x)", "#1234567", "", None, "url(x)"):
        assert safe_color(bad) == FALLBACK_COLOR


# ------------------------------------------------------------------ lengths and choices

def account_form(**extra):
    return {"name": "Acct", "account_type": "checking", "asset_class": "cash", "is_asset": "true", **extra}


@pytest.mark.parametrize("field, value", [("name", "x" * 256), ("institution", "x" * 256),
                                          ("account_type", "bogus"), ("asset_class", "bogus")])
def test_bad_manual_account_fields_are_400(client, field, value):  # noqa: F811
    response = post(client, "/accounts/manual", account_form(**{field: value}))
    assert response.status_code == 400, response.text


@pytest.mark.parametrize("field, value", [("name", "x" * 256), ("account_type", "bogus"), ("asset_class", "bogus")])
def test_bad_account_edit_fields_are_400(client, field, value):  # noqa: F811
    response = post(client, f"/accounts/{IDS['checking']}", account_form(**{field: value}), method="PUT")
    assert response.status_code == 400, response.text


def test_long_category_name_and_rule_pattern_are_400(client):  # noqa: F811
    assert post(client, "/categories/", {"name": "x" * 101, "color": "#123456"}).status_code == 400
    response = post(client, f"/categories/{IDS['groceries']}/rules",
                    {"pattern": "p" * 256, "match_type": "contains"})
    assert response.status_code == 400
    assert "255 characters" in response.text


def test_out_of_range_rule_priority_is_refused(client):  # noqa: F811
    response = post(client, f"/categories/{IDS['groceries']}/rules",
                    {"pattern": "big", "match_type": "contains", "priority": str(2 ** 40)})
    assert response.status_code == 422


@pytest.mark.parametrize("field, size", [("name", 256), ("address", 501), ("city", 101), ("state", 51), ("zip_code", 21)])
def test_long_property_fields_are_400(client, field, size):  # noqa: F811
    data = {"name": "Home", "address": "1 Main", "city": "Town", "state": "VA", "zip_code": "12345"}
    data[field] = "9" * size
    response = post(client, "/properties/", data)
    assert response.status_code == 400, response.text


def manual_txn(**extra):
    return {"account_id": str(IDS["checking"]), "txn_date": "2026-06-01", "description": "Lunch",
            "amount": "-12.00", **extra}


@pytest.mark.parametrize("extra, message", [
    ({"description": "d" * 501}, "500 characters"),
    ({"txn_date": "0001-01-01"}, "valid date"),
    ({"txn_date": "9999-12-31"}, "valid date"),
])
def test_bad_manual_transactions_show_an_error(client, extra, message):  # noqa: F811
    response = post(client, "/transactions/manual", manual_txn(**extra))
    assert response.status_code == 200   # the form is shown again with the error
    assert message in response.text


def test_early_due_date_drilldown_is_400(client):  # noqa: F811
    response = client.get(f"/payments/{IDS['credit']}/estimated-drilldown?due_date=0001-01-01")
    assert response.status_code == 400


def test_huge_transactions_page_is_refused(client):  # noqa: F811
    assert client.get("/transactions/?page=100000000000000000000").status_code == 422


def test_csv_with_an_oversized_field_shows_the_import_error(client):  # noqa: F811
    csv_text = "date,total assets,total liabilities\n2026-01-01,\"" + "1" * 200_000 + "\",0\n"
    response = client.post("/settings/import-history", headers=ORIGIN,
                           files={"file": ("history.csv", csv_text.encode(), "text/csv")})
    assert response.status_code == 200
    assert "be read (field larger than field limit" in response.text


def test_merged_account_name_fits_its_column():
    from app.models import Account
    from app.text import column_limit

    suffix = " (Merged)"
    name = "n" * 255
    merged = name[: column_limit(Account.name) - len(suffix)] + suffix
    assert len(merged) == 255 and merged.endswith(suffix)


# ------------------------------------------------------------------ search

def test_search_treats_percent_and_underscore_literally(client):  # noqa: F811
    for description in ("Promo 50% off", "Promo 500 off"):
        assert post(client, "/transactions/manual",
                    manual_txn(description=description, txn_date="2026-05-02",
                               amount="-1.00" if "%" in description else "-2.00")).status_code == 200
    page = client.get("/transactions/?search=50%25").text
    assert "Promo 50% off" in page and "Promo 500 off" not in page
