"""Startup secret validation (app/config.py validate_settings)."""
import logging
import re
from pathlib import Path

import pytest
from cryptography.fernet import Fernet

from app.auth import hash_password
from app.config import (
    PLACEHOLDER_PASSWORDS,
    PLACEHOLDER_SECRET_KEYS,
    RECOMMENDED_SECRET_KEY_LENGTH,
    Settings,
    validate_settings,
)

REPO_ROOT = Path(__file__).resolve().parent.parent
STRONG_KEY = "k" * 64
STRONG_PASSWORD = "a-real-password-nobody-guesses"


def make_settings(**overrides) -> Settings:
    values = {
        "secret_key": STRONG_KEY,
        "encryption_key": Fernet.generate_key().decode(),
        "auth_enabled": True,
        "auth_password": STRONG_PASSWORD,
    }
    values.update(overrides)
    return Settings(_env_file=None, **values)


def test_valid_settings_boot_without_warning(caplog):
    with caplog.at_level(logging.WARNING, logger="app.config"):
        validate_settings(make_settings())
    assert not caplog.records


@pytest.mark.parametrize("placeholder", sorted(PLACEHOLDER_SECRET_KEYS))
@pytest.mark.parametrize("variant", [str, str.upper, lambda v: f"  {v}  "])
def test_placeholder_secret_key_refuses_to_boot(placeholder, variant):
    with pytest.raises(RuntimeError, match="SECRET_KEY"):
        validate_settings(make_settings(secret_key=variant(placeholder)))


@pytest.mark.parametrize("value", ["", "   "])
def test_empty_secret_key_refuses_to_boot(value):
    with pytest.raises(RuntimeError, match="SECRET_KEY"):
        validate_settings(make_settings(secret_key=value))


def test_short_real_secret_key_boots_with_warning(caplog):
    # Regression guard for production: a real 25-character key must keep booting.
    key = "not-a-real-key-0123456789"
    assert len(key) == 25
    with caplog.at_level(logging.WARNING, logger="app.config"):
        validate_settings(make_settings(secret_key=key))
    messages = [r.getMessage() for r in caplog.records]
    assert any("only 25 characters" in m for m in messages)
    assert all(key not in m for m in messages), "the key itself must never be logged"


def test_secret_key_at_recommended_length_has_no_warning(caplog):
    with caplog.at_level(logging.WARNING, logger="app.config"):
        validate_settings(make_settings(secret_key="z" * RECOMMENDED_SECRET_KEY_LENGTH))
    assert not caplog.records


@pytest.mark.parametrize("placeholder", sorted(PLACEHOLDER_PASSWORDS))
@pytest.mark.parametrize("variant", [str, str.upper, lambda v: f" {v} "])
def test_placeholder_password_refuses_to_boot(placeholder, variant):
    with pytest.raises(RuntimeError, match="AUTH_PASSWORD"):
        validate_settings(make_settings(auth_password=variant(placeholder)))


@pytest.mark.parametrize("value", ["", "  "])
def test_empty_password_refuses_to_boot(value):
    # A plain-text empty password would otherwise accept an empty login.
    with pytest.raises(RuntimeError, match="AUTH_PASSWORD"):
        validate_settings(make_settings(auth_password=value))


@pytest.mark.parametrize("value", ["admin", ""])
def test_password_not_checked_when_auth_disabled(value):
    validate_settings(make_settings(auth_enabled=False, auth_password=value))


@pytest.mark.parametrize(
    "password",
    [
        "sha256:" + "ab" * 32,
        hash_password("correct horse", iterations=1_000),
    ],
)
def test_hashed_password_formats_are_accepted(password):
    validate_settings(make_settings(auth_password=password))


DOCS_WITH_EXAMPLES = sorted(str(p.relative_to(REPO_ROOT)) for p in (REPO_ROOT / "docs").rglob("*.md"))


def test_example_encryption_key_refuses_to_boot():
    """The docs' example would boot and only fail once SimpleFIN is saved."""
    with pytest.raises(RuntimeError, match="ENCRYPTION_KEY is still the example"):
        validate_settings(make_settings(encryption_key="replace-with-a-fernet-key"))


@pytest.mark.parametrize("doc", [".env.example", "README.md", *DOCS_WITH_EXAMPLES])
def test_documented_encryption_keys_are_rejected(doc):
    from app.config import PLACEHOLDER_ENCRYPTION_KEYS
    for value in _documented_examples(REPO_ROOT / doc, "ENCRYPTION_KEY"):
        assert not value or value.lower() in PLACEHOLDER_ENCRYPTION_KEYS, f"{doc}: ENCRYPTION_KEY={value}"


def test_missing_encryption_key_still_refuses_to_boot():
    with pytest.raises(RuntimeError, match="ENCRYPTION_KEY"):
        validate_settings(make_settings(encryption_key=None))


def _documented_examples(path: Path, name: str) -> list[str]:
    text = path.read_text(encoding="utf-8")
    return [m.strip() for m in re.findall(rf"^{name}=(.*)$", text, flags=re.MULTILINE)]


@pytest.mark.parametrize("doc", [".env.example", "README.md", *DOCS_WITH_EXAMPLES])
def test_documented_placeholders_are_rejected(doc):
    """If a doc's example value changes, the reject sets must be updated too.
    Covers the docs too (the deploy guides show .env examples): a copied example
    must never boot."""
    path = REPO_ROOT / doc
    secret_keys = _documented_examples(path, "SECRET_KEY")
    passwords = _documented_examples(path, "AUTH_PASSWORD")
    if doc in (".env.example", "README.md"):
        assert secret_keys and passwords, f"{doc} no longer shows SECRET_KEY/AUTH_PASSWORD examples"
    for value in secret_keys:
        assert value.lower() in PLACEHOLDER_SECRET_KEYS, f"{doc}: SECRET_KEY={value} would boot"
    for value in passwords:
        assert value.lower() in PLACEHOLDER_PASSWORDS, f"{doc}: AUTH_PASSWORD={value} would boot"
