"""Non-ASCII passwords are compared, not crashed on.

Regression for ROADMAP B-1: ``hmac.compare_digest`` raises TypeError for ``str``
arguments with non-ASCII characters, so typing "pässword" at the login form (or
configuring one) returned a 500 instead of a yes or no.
"""
import hashlib

import pytest

from app.auth import verify_password

PASSWORD = "pässwörd-🔑"


def _sha256(value):
    return "sha256:" + hashlib.sha256(value.encode("utf-8")).hexdigest()


def _pbkdf2(value, salt="NaCl", iterations=1000):
    digest = hashlib.pbkdf2_hmac("sha256", value.encode("utf-8"), salt.encode("utf-8"), iterations).hex()
    return f"pbkdf2_sha256${iterations}${salt}${digest}"


@pytest.mark.parametrize("configured", [PASSWORD, _sha256(PASSWORD), _pbkdf2(PASSWORD)],
                         ids=["plain", "sha256", "pbkdf2"])
def test_non_ascii_password_matches_every_format(configured):
    assert verify_password(PASSWORD, configured) is True
    assert verify_password("passwort", configured) is False


@pytest.mark.parametrize("configured", ["ascii-only-secret", _sha256("x"), _pbkdf2("x")],
                         ids=["plain", "sha256", "pbkdf2"])
def test_non_ascii_attempt_against_ascii_config_is_rejected(configured):
    assert verify_password(PASSWORD, configured) is False


def test_non_ascii_in_a_malformed_hash_is_rejected_not_raised():
    assert verify_password("x", "sha256:ü" + "0" * 63) is False


def test_ascii_passwords_unchanged():
    assert verify_password("hunter2", "hunter2") is True
    assert verify_password("hunter2", _sha256("hunter2")) is True
    assert verify_password("hunter2", _pbkdf2("hunter2")) is True
    assert verify_password("hunter3", "hunter2") is False


def test_login_form_with_non_ascii_password_returns_a_page(monkeypatch):
    """Through the real login route: a wrong non-ASCII password is a failed login, not a 500."""
    from fastapi.testclient import TestClient

    from app.config import get_settings

    monkeypatch.setenv("SECRET_KEY", "auth-test-secret-key-0123456789abcdef")
    monkeypatch.setenv("AUTH_ENABLED", "true")
    monkeypatch.setenv("AUTH_PASSWORD", "correct-horse-battery")
    get_settings.cache_clear()
    try:
        from app.main import app
        from app.rate_limit import limiter

        monkeypatch.setattr(limiter, "enabled", False)
        client = TestClient(app, base_url="https://testserver", raise_server_exceptions=False)
        response = client.post("/login", data={"username": get_settings().auth_username, "password": PASSWORD,
                                               "next": "/"},
                               headers={"Origin": "https://testserver"}, follow_redirects=False)
        assert response.status_code < 500, response.text
        assert response.status_code != 303  # not logged in
    finally:
        get_settings.cache_clear()
