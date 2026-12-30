"""Malformed or unknown IDs in a URL get a 4xx, never a 500.

Regression for ROADMAP B-4. Routers parsed path IDs with a bare ``uuid.UUID()``,
so ``/transactions/not-a-uuid/edit`` raised ValueError and returned 500.

Every route with an ``{..._id}`` path parameter is read from the OpenAPI schema
(the same source test_page_smoke uses), so a new route is probed automatically.
Each is requested with a malformed ID and with a well-formed ID that matches no
row. Requests carry no form body: routes that require fields answer 422 before
the handler runs, which is fine; the point is that nothing answers 500.
"""
import re
import uuid

import pytest
from fastapi.testclient import TestClient

from tests.seed_data import IDS
from tests.test_page_smoke import PAGES, POSTGRES_ONLY, _url, client, smoke_app  # noqa: F401  (fixtures)

BAD_IDS = {"malformed": "not-a-uuid", "unknown": str(uuid.UUID(int=0xB4))}

# Path parameters that are not UUIDs.
NOT_UUID_PARAMS = {"comparison_id"}


def _id_routes(app):
    for path, item in app.openapi()["paths"].items():
        params = re.findall(r"{(\w+)}", path)
        if not any(p.endswith("_id") and p not in NOT_UUID_PARAMS for p in params):
            continue
        for method in item:
            yield method.upper(), path, params


def _probe(client, method, path, params, bad):  # noqa: F811
    url = path
    for param in params:
        url = url.replace("{" + param + "}", bad if param not in NOT_UUID_PARAMS else "1")
    return client.request(method, url, headers={"Origin": "https://testserver"},
                          follow_redirects=False)


@pytest.mark.parametrize("kind", BAD_IDS)
def test_bad_path_ids_never_500(client, kind):  # noqa: F811
    # Same login session, but a crash comes back as a 500 instead of raising,
    # so one run lists every failing route.
    probe = TestClient(client.app, base_url="https://testserver", cookies=client.cookies,
                       raise_server_exceptions=False)
    failures = []
    routes = list(_id_routes(client.app))
    assert len(routes) > 20, "OpenAPI enumeration found too few routes"
    for method, path, params in routes:
        response = _probe(probe, method, path, params, BAD_IDS[kind])
        if response.status_code >= 500:
            failures.append(f"{method} {path}: {response.status_code}")
    assert not failures, "\n".join(failures)


def _query_id_params(app):
    """Query parameters named like an ID, per GET path, from the OpenAPI schema."""
    found = {}
    for path, item in app.openapi()["paths"].items():
        get = item.get("get")
        if not get:
            continue
        names = [p["name"] for p in get.get("parameters", [])
                 if p["in"] == "query" and (p["name"].endswith("_id") or p["name"] == "category")]
        if names:
            found[path] = names
    return found


@pytest.mark.parametrize("kind", BAD_IDS)
def test_bad_query_ids_never_500(client, kind):  # noqa: F811
    """Same for IDs in the query string (drilldown filters, account pickers)."""
    probe = TestClient(client.app, base_url="https://testserver", cookies=client.cookies,
                       raise_server_exceptions=False)
    params_by_path = _query_id_params(client.app)
    assert params_by_path, "OpenAPI enumeration found no ID query parameters"
    failures = []
    for route, template in PAGES:
        if route not in params_by_path:
            continue
        if client.backend == "sqlite" and route in POSTGRES_ONLY:
            continue
        base = _url(template)
        for name in params_by_path[route]:
            sep = "&" if "?" in base else "?"
            url = re.sub(rf"([?&]){name}=[^&]*", rf"\g<1>{name}={BAD_IDS[kind]}", base)
            if url == base:
                url = f"{base}{sep}{name}={BAD_IDS[kind]}"
            response = probe.get(url, follow_redirects=False)
            if response.status_code >= 500:
                failures.append(f"GET {url}: {response.status_code}")
    assert not failures, "\n".join(failures)


# ---------------------------------------------------------------- IDs in forms
# A malformed ID raised in uuid.UUID(); an unknown one broke the foreign key on
# Postgres. Both were 500s. The Postgres pass is the real check for "unknown".

ORIGIN = {"Origin": "https://testserver"}


def _probe_client(client):  # noqa: F811
    return TestClient(client.app, base_url="https://testserver", cookies=client.cookies,
                      raise_server_exceptions=False)


@pytest.mark.parametrize("kind", BAD_IDS)
def test_transaction_category_must_exist(client, kind):  # noqa: F811
    probe = _probe_client(client)
    bad = BAD_IDS[kind]
    txn = str(IDS["txn_spend"])

    response = probe.put(f"/transactions/{txn}", data={"category_id": bad}, headers=ORIGIN)
    assert response.status_code == 400, response.text[:300]

    response = probe.post("/transactions/bulk-categorize",
                          data={"transaction_ids": [txn], "category_id": bad}, headers=ORIGIN)
    assert response.status_code == 400, response.text[:300]

    response = probe.post("/transactions/bulk-update",
                          data={"transaction_ids": [txn], "category_id": bad}, headers=ORIGIN)
    assert response.status_code == 400, response.text[:300]

    response = probe.post("/transactions/manual", headers=ORIGIN, data={
        "account_id": str(IDS["checking"]), "txn_date": "2026-01-05", "description": "B-4 probe",
        "amount": "-1.00", "category_id": bad})
    # The form, re-rendered with the error: 200 so htmx swaps it into the dialog.
    assert response.status_code == 200, response.text[:300]
    assert "Invalid category selection." in response.text
    assert "B-4 probe" in response.text


def test_bulk_update_whitespace_category_is_rejected_not_uncategorized(client):  # noqa: F811
    """Uncategorized has its own value on bulk-update ('__uncategorized__'). An empty
    field becomes the '__keep__' default in FastAPI; whitespace used to be a 400
    from uuid.UUID() and must not now clear categories."""
    response = _probe_client(client).post(
        "/transactions/bulk-update",
        data={"transaction_ids": [str(IDS["txn_spend"])], "category_id": "  "}, headers=ORIGIN)
    assert response.status_code == 400


def test_valid_category_still_saves(client):  # noqa: F811
    response = _probe_client(client).put(
        f"/transactions/{IDS['txn_spend']}", data={"category_id": str(IDS["groceries"])}, headers=ORIGIN)
    assert response.status_code == 200, response.text[:300]


def _property_form(**overrides):
    form = {"name": "B-4 House", "address": "1 Main St", "city": "Town", "state": "VA",
            "zip_code": "22000", "purchase_date": "2020-05-01", "ownership_percent": "100"}
    form.update(overrides)
    return form


@pytest.mark.parametrize("overrides, message", [
    ({"loan_account_id": BAD_IDS["malformed"]}, "Invalid loan account."),
    ({"loan_account_id": BAD_IDS["unknown"]}, "Invalid loan account."),
    ({"purchase_date": "05/01/2020"}, "Purchase date must be a valid date."),
    ({"purchase_date": "2020-02-30"}, "Purchase date must be a valid date."),
], ids=["malformed-loan", "unknown-loan", "us-date", "impossible-date"])
def test_property_form_rejects_bad_loan_and_date(client, overrides, message):  # noqa: F811
    probe = _probe_client(client)
    response = probe.post("/properties/", data=_property_form(**overrides), headers=ORIGIN)
    assert response.status_code == 400, response.text[:300]
    assert message in response.text
    response = probe.put(f"/properties/{IDS['property']}", data=_property_form(**overrides), headers=ORIGIN)
    assert response.status_code == 400, response.text[:300]
    assert message in response.text


def test_payments_drilldown_bad_id_is_404(client):  # noqa: F811
    """It returned 400 for a malformed path ID, unlike every other route."""
    response = client.get("/payments/not-a-uuid/estimated-drilldown", params={"due_date": "2026-12-25"})
    assert response.status_code == 404
