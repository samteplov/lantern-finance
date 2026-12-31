"""Login sessions end when the credentials change (ROADMAP B-12).

A session cookie stayed valid for its whole 14 days even after AUTH_PASSWORD
was changed, so changing the password didn't sign out a stolen session.
Sessions now carry a fingerprint of the credentials they were made with.
"""
import base64
import json
import threading

import pytest
from fastapi.testclient import TestClient
from itsdangerous import TimestampSigner
from pydantic import ValidationError

from app.auth import SESSION_FINGERPRINT_KEY, session_fingerprint, session_is_valid
from app.config import Settings, get_settings
from tests.test_page_smoke import SMOKE_PASSWORD, smoke_app  # noqa: F401

ORIGIN = {"Origin": "https://testserver"}
PROTECTED = "/__no-such-page"  # 404 when signed in, redirect to login when not


@pytest.fixture
def web(smoke_app, monkeypatch):  # noqa: F811
    from app.rate_limit import limiter

    monkeypatch.setattr(limiter, "enabled", False)
    get_settings.cache_clear()
    yield TestClient(smoke_app, base_url="https://testserver")
    monkeypatch.undo()
    get_settings.cache_clear()


def log_in(web, password=SMOKE_PASSWORD):
    response = web.post("/login", data={"username": get_settings().auth_username, "password": password, "next": "/"},
                        headers=ORIGIN, follow_redirects=False)
    assert response.status_code == 303, response.text
    return response


def change_env(monkeypatch, **values):
    for key, value in values.items():
        monkeypatch.setenv(key, value)
    get_settings.cache_clear()


def signed_in(web):
    return web.get(PROTECTED, follow_redirects=False).status_code == 404


def test_login_works_and_session_is_kept(web):
    log_in(web)
    assert signed_in(web)
    assert web.get("/login", follow_redirects=False).status_code == 303


def test_password_change_signs_existing_sessions_out(web, monkeypatch):
    log_in(web)
    change_env(monkeypatch, AUTH_PASSWORD="a-brand-new-password-123")
    response = web.get(PROTECTED, follow_redirects=False)
    assert response.status_code == 302
    assert response.headers["location"].startswith("/login")
    # and the stale session is gone for good, even if the old password comes back
    change_env(monkeypatch, AUTH_PASSWORD=SMOKE_PASSWORD)
    assert not signed_in(web)
    log_in(web)
    assert signed_in(web)


def test_htmx_request_gets_401_after_a_password_change(web, monkeypatch):
    log_in(web)
    change_env(monkeypatch, AUTH_PASSWORD="a-brand-new-password-123")
    response = web.get(PROTECTED, headers={"HX-Request": "true"}, follow_redirects=False)
    assert response.status_code == 401
    assert response.headers["HX-Redirect"].startswith("/login")


def test_login_page_shows_the_form_for_a_stale_session(web, monkeypatch):
    log_in(web)
    change_env(monkeypatch, AUTH_PASSWORD="a-brand-new-password-123")
    response = web.get("/login", follow_redirects=False)
    assert response.status_code == 200


def test_username_change_also_signs_out(web, monkeypatch):
    log_in(web)
    change_env(monkeypatch, AUTH_USERNAME="someone-else")
    assert not signed_in(web)


def legacy_cookie(app, data):
    """A session cookie as SessionMiddleware wrote it before fingerprints.

    Signed with the middleware's own key: app.main may have been imported by
    an earlier test with a different SECRET_KEY than get_settings() has now.
    """
    from starlette.middleware.sessions import SessionMiddleware

    (middleware,) = [m for m in app.user_middleware if m.cls is SessionMiddleware]
    payload = base64.b64encode(json.dumps(data).encode())
    return TimestampSigner(str(middleware.kwargs["secret_key"])).sign(payload).decode()


def test_sessions_from_before_the_upgrade_stay_signed_in(web, monkeypatch):
    """Deploying this must not sign anyone out."""
    web.cookies.set("session", legacy_cookie(web.app, {"authenticated": True}), domain="testserver.local")
    response = web.get(PROTECTED, follow_redirects=False)
    assert response.status_code == 404
    assert "session=" in response.headers.get("set-cookie", "")  # now carries the fingerprint
    assert signed_in(web)
    # ...and from then on it ends with a password change like any other session
    change_env(monkeypatch, AUTH_PASSWORD="a-brand-new-password-123")
    assert not signed_in(web)


def test_unauthenticated_session_is_still_refused(web):
    web.cookies.set("session", legacy_cookie(web.app, {"something": "else"}), domain="testserver.local")
    assert not signed_in(web)


def test_cookie_lifetime_defaults_to_the_old_14_days(web):
    response = log_in(web)
    assert "Max-Age=1209600" in response.headers["set-cookie"]


def test_session_middleware_uses_the_setting(smoke_app):  # noqa: F811
    from starlette.middleware.sessions import SessionMiddleware

    (middleware,) = [m for m in smoke_app.user_middleware if m.cls is SessionMiddleware]
    assert middleware.kwargs["max_age"] == get_settings().session_max_age_days * 86400


def test_session_lifetime_setting():
    assert Settings(_env_file=None).session_max_age_days == 14
    assert Settings(_env_file=None, session_max_age_days=1).session_max_age_days == 1
    for bad in (0, -1, 366):
        with pytest.raises(ValidationError):
            Settings(_env_file=None, session_max_age_days=bad)


def test_fingerprint_is_keyed_and_reveals_nothing():
    a = Settings(_env_file=None, secret_key="k" * 40, auth_password="hunter2-hunter2")
    b = Settings(_env_file=None, secret_key="j" * 40, auth_password="hunter2-hunter2")
    assert session_fingerprint(a) == session_fingerprint(a)
    assert session_fingerprint(a) != session_fingerprint(b)
    assert "hunter2" not in session_fingerprint(a)


def test_session_is_valid_rules():
    settings = Settings(_env_file=None, secret_key="k" * 40, auth_password="pw-one-two-three")
    assert not session_is_valid({}, settings)
    assert not session_is_valid({"authenticated": False}, settings)
    assert not session_is_valid({"authenticated": True, SESSION_FINGERPRINT_KEY: "wrong"}, settings)
    legacy = {"authenticated": True}
    assert session_is_valid(legacy, settings)
    assert legacy[SESSION_FINGERPRINT_KEY] == session_fingerprint(settings)


def test_password_check_runs_off_the_event_loop(web, monkeypatch):
    """B-10: PBKDF2 must not block other requests while it runs."""
    from app.routers import auth as auth_router

    threads = []
    real = auth_router.verify_password

    def recording(password, configured):
        threads.append(threading.current_thread())
        return real(password, configured)

    monkeypatch.setattr(auth_router, "verify_password", recording)
    log_in(web)
    assert threads and threads[0] is not threading.main_thread()
    response = web.post("/login", data={"username": get_settings().auth_username, "password": "wrong", "next": "/"},
                        headers=ORIGIN, follow_redirects=False)
    assert response.status_code == 401
    assert "Invalid username or password" in response.text


def test_login_redirect_keeps_the_query_string(web):
    """/budgets/?period=2026-10 while signed out used to land on /budgets/ after login."""
    response = web.get("/budgets/?period=2026-10", follow_redirects=False)
    assert response.headers["location"] == "/login?next=%2Fbudgets%2F%3Fperiod%3D2026-10"


@pytest.mark.parametrize("bad", [
    "//evil.example", "/\\evil.example", "https://evil.example",
    # Browsers drop tabs/newlines ("/\t/evil" is "//evil") and read "\\" as "/".
    "/\t/evil.example", "/\n/evil.example", "/\r//evil.example", "/x\\..\\\\evil.example",
    "/\x00//evil.example", "/\x7f/evil.example",
])
def test_next_never_leaves_the_site(bad):
    from app.auth import sanitize_next_path
    assert sanitize_next_path(bad) == "/"
    assert sanitize_next_path("/budgets/?period=2026-10") == "/budgets/?period=2026-10"
