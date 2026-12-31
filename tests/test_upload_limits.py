"""Oversized uploads are refused before they are read (ROADMAP B-11).

Starlette spooled the whole multipart body to disk before the route's own size
check ran, so a multi-GB "receipt" or "CSV" filled the disk first.
"""
import re

import pytest
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, PlainTextResponse
from fastapi.testclient import TestClient

from app.upload_limits import MULTIPART_OVERHEAD, UploadLimit, UploadSizeLimitMiddleware
from tests.test_page_smoke import client, smoke_app  # noqa: F401
from tests.seed_data import IDS

LIMIT = 1000


def make_app(seen):
    app = FastAPI()

    @app.post("/upload")
    async def upload(request: Request):
        body = await request.body()
        seen.append(len(body))
        return PlainTextResponse(f"got {len(body)}")

    @app.post("/other")
    async def other(request: Request):
        return PlainTextResponse(f"got {len(await request.body())}")

    @app.post("/stream-then-read")
    async def stream_then_read(request: Request):
        return PlainTextResponse("ok")

    app.add_middleware(UploadSizeLimitMiddleware, limits=[
        UploadLimit("POST", re.compile(r"/upload"), LIMIT,
                    lambda: JSONResponse({"detail": "too big"}, status_code=413)),
    ])
    return app


@pytest.fixture
def mini():
    seen = []
    return TestClient(make_app(seen)), seen


def chunks(total, size=100):
    sent = 0
    while sent < total:
        piece = min(size, total - sent)
        sent += piece
        yield b"x" * piece


def test_small_upload_passes(mini):
    web, seen = mini
    response = web.post("/upload", content=b"x" * LIMIT)
    assert response.text == f"got {LIMIT}"
    assert seen == [LIMIT]


def test_declared_length_over_the_limit_is_refused_unread(mini):
    web, seen = mini
    response = web.post("/upload", content=b"x" * (LIMIT + 1))
    assert response.status_code == 413
    assert response.json() == {"detail": "too big"}
    assert seen == []


def test_undeclared_length_stops_at_the_limit(mini):
    web, seen = mini
    response = web.post("/upload", content=chunks(LIMIT * 50))
    assert response.status_code == 413
    assert seen == []


def test_undeclared_small_body_passes(mini):
    web, seen = mini
    response = web.post("/upload", content=chunks(LIMIT))
    assert response.text == f"got {LIMIT}"


def test_unparseable_length_falls_back_to_counting(mini):
    web, seen = mini
    response = web.post("/upload", content=b"x" * 10, headers={"content-length": "10"})
    assert response.text == "got 10"


def test_other_paths_and_methods_are_untouched(mini):
    web, _ = mini
    assert web.post("/other", content=b"x" * (LIMIT * 5)).text == f"got {LIMIT * 5}"
    assert web.get("/upload").status_code == 405


def test_unrelated_errors_still_propagate():
    app = FastAPI()

    @app.post("/upload")
    async def upload(request: Request):
        await request.body()
        raise RuntimeError("route bug")

    app.add_middleware(UploadSizeLimitMiddleware, limits=[
        UploadLimit("POST", re.compile(r"/upload"), LIMIT, lambda: JSONResponse({}, status_code=413)),
    ])
    web = TestClient(app, raise_server_exceptions=False)
    assert web.post("/upload", content=b"x").status_code == 500


# ---------------------------------------------------------------- the real routes

ORIGIN = {"Origin": "https://testserver"}


def multipart(name, filename, size, content_type):
    return {name: (filename, b"x" * size, content_type)}


def test_real_app_registers_the_limit_outermost(smoke_app):  # noqa: F811
    assert smoke_app.user_middleware[0].cls is UploadSizeLimitMiddleware


def test_oversized_csv_import_gets_the_usual_message(client):  # noqa: F811
    from app.routers.settings import MAX_IMPORT_FILE_SIZE

    response = client.post("/settings/import-history", headers=ORIGIN,
                           files=multipart("file", "big.csv", MAX_IMPORT_FILE_SIZE + MULTIPART_OVERHEAD + 1, "text/csv"))
    assert response.status_code == 200
    assert "History import failed." in response.text
    assert "CSV file is too large (max 5 MB)." in response.text


def test_oversized_receipt_gets_413(client):  # noqa: F811
    from app.routers.rental_details import MAX_RECEIPT_BYTES

    url = f"/properties/{IDS['property']}/transactions/{IDS['txn_repair']}/receipts"
    response = client.post(url, headers=ORIGIN, files=multipart(
        "receipt", "big.pdf", MAX_RECEIPT_BYTES + MULTIPART_OVERHEAD + 1, "application/pdf"))
    assert response.status_code == 413
    assert response.json() == {"detail": "PDF receipts must be 10 MB or smaller"}


def test_streamed_oversized_receipt_gets_413(client):  # noqa: F811
    from app.routers.rental_details import MAX_RECEIPT_BYTES

    url = f"/properties/{IDS['property']}/transactions/{IDS['txn_repair']}/receipts"
    boundary = "b0undary"
    head = (f"--{boundary}\r\nContent-Disposition: form-data; name=\"receipt\"; filename=\"big.pdf\"\r\n"
            "Content-Type: application/pdf\r\n\r\n").encode()

    def body():
        yield head
        yield from chunks(MAX_RECEIPT_BYTES + MULTIPART_OVERHEAD + 1, size=1024 * 1024)
        yield f"\r\n--{boundary}--\r\n".encode()

    response = client.post(url, content=body(),
                           headers={**ORIGIN, "Content-Type": f"multipart/form-data; boundary={boundary}"})
    assert response.status_code == 413


def test_normal_receipt_upload_still_works(client):  # noqa: F811
    url = f"/properties/{IDS['property']}/transactions/{IDS['txn_repair']}/receipts"
    pdf = b"%PDF-1.4\n" + b"0" * 2000 + b"\n%%EOF\n"
    response = client.post(url, headers=ORIGIN, files={"receipt": ("ok.pdf", pdf, "application/pdf")},
                           follow_redirects=False)
    assert response.status_code == 303


def test_upload_to_the_public_login_form_is_refused_unread(smoke_app, monkeypatch):  # noqa: F811
    """/login is public; Starlette spools file parts to a temp file before the
    route runs, so a large upload there could fill the disk without signing in."""
    import starlette.formparsers

    spooled = []
    real = starlette.formparsers.SpooledTemporaryFile

    def spy(*args, **kwargs):
        spooled.append(True)
        return real(*args, **kwargs)

    monkeypatch.setattr(starlette.formparsers, "SpooledTemporaryFile", spy)
    anonymous = TestClient(smoke_app, base_url="https://testserver")
    response = anonymous.post("/login", headers=ORIGIN,
                              files=multipart("junk", "big.bin", 2 * 1024 * 1024, "application/octet-stream"))
    assert response.status_code == 413
    assert spooled == []


def test_large_bodies_are_refused_on_every_route(client):  # noqa: F811
    from app.main import MAX_FORM_BYTES

    big = {"description": "x" * (MAX_FORM_BYTES + 1)}
    for method in ("post", "put", "patch", "delete"):
        response = client.request(method.upper(), "/transactions/", headers=ORIGIN, data=big)
        assert response.status_code == 413, method
    # A newline in the decoded path doesn't slip past the default rule.
    response = client.post("/transactions/%0A", headers=ORIGIN, data=big)
    assert response.status_code == 413
    # An ordinary form is unaffected.
    assert client.post("/categories/", headers=ORIGIN, data={"name": "Ok"}).status_code != 413
