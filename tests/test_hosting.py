"""Running behind a hosting platform's proxy (docs/deploy): Postgres URLs as
platforms give them, and PUBLIC_HOSTS for the cross-site request check."""
from pathlib import Path

import pytest

from app.config import Settings, normalize_database_url
from tests.test_page_smoke import client, smoke_app  # noqa: F401 (fixtures)


@pytest.mark.parametrize("given,expected", [
    ("postgres://u:p@db.internal:5432/app", "postgresql+asyncpg://u:p@db.internal:5432/app"),
    ("postgresql://u:p@host/app", "postgresql+asyncpg://u:p@host/app"),
    ("postgresql://u:p@host/app?sslmode=require", "postgresql+asyncpg://u:p@host/app?ssl=require"),
    ("postgresql+asyncpg://u:p@host/app?sslmode=verify-full&x=1",
     "postgresql+asyncpg://u:p@host/app?ssl=verify-full&x=1"),
    # Unchanged: what every existing install uses, and non-Postgres URLs.
    ("postgresql+asyncpg://user:pass@db:5432/finance", "postgresql+asyncpg://user:pass@db:5432/finance"),
    ("postgresql+asyncpg://u:p%40x@host/app?ssl=require", "postgresql+asyncpg://u:p%40x@host/app?ssl=require"),
    ("sqlite+aiosqlite:///./x.db", "sqlite+aiosqlite:///./x.db"),
    # Only the sslmode key changes; other values stay byte for byte.
    ("postgresql://u:p@h/db?sslmode=require&sslrootcert=/a/b.pem&application_name=&options=-c%20x%3Dy",
     "postgresql+asyncpg://u:p@h/db?ssl=require&sslrootcert=/a/b.pem&application_name=&options=-c%20x%3Dy"),
    ("postgresql+asyncpg://u:p@h/db?fallback_sslmode=x", "postgresql+asyncpg://u:p@h/db?fallback_sslmode=x"),
])
def test_database_url_is_normalized(given, expected):
    assert normalize_database_url(given) == expected
    assert Settings(database_url=given, encryption_key="x").database_url == expected


def test_public_hosts_parse():
    assert Settings(public_hosts=" Finance.Example.com, app.fly.dev ,").public_host_set == {
        "finance.example.com", "app.fly.dev"}
    assert Settings().public_host_set == frozenset()
    assert Settings(public_hosts="https://Finance.example.com/, ,app.example.com:8443").public_host_set == {
        "finance.example.com", "app.example.com:8443"}


def test_alembic_takes_a_percent_encoded_password(monkeypatch):
    """env.py hands the URL to ConfigParser, which would read %40 as interpolation."""
    import runpy

    from alembic.config import Config

    import app.config
    url = "postgresql+asyncpg://u:p%40ss@db.example.com:5432/app?ssl=require"
    monkeypatch.setattr(app.config, "get_settings", lambda: Settings(database_url=url, encryption_key="x"))
    config = Config()  # no ini file: env.py then skips fileConfig, which would reset logging
    seen = {}

    class FakeContext:
        def __init__(self):
            self.config = config

        def is_offline_mode(self):
            seen["url"] = config.get_main_option("sqlalchemy.url")
            raise SystemExit  # stop before connecting

    import alembic
    monkeypatch.setattr(alembic, "context", FakeContext())
    with pytest.raises(SystemExit):
        runpy.run_path(str(ROOT / "alembic" / "env.py"))
    assert seen["url"] == url


def test_public_hosts_let_the_platform_domain_post(client, monkeypatch):  # noqa: F811
    """A proxy that sends an internal Host: allowed only for listed public hosts."""
    import app.main as main

    def post(origin):
        return client.post("/settings/timezone", data={"timezone": ""},
                           headers={"Origin": origin, "Host": "internal-host:8000"})
    assert post("https://finance.example.com").status_code == 403
    monkeypatch.setattr(main.settings, "public_hosts", "finance.example.com")
    assert post("https://finance.example.com").status_code != 403
    assert post("https://evil.example.net").status_code == 403   # still blocks other sites


ROOT = Path(__file__).resolve().parent.parent


def test_caddy_tls_defaults_to_the_internal_ca():
    """CADDY_TLS switches Caddy to Let's Encrypt; unset it stays on the LAN CA."""
    caddyfile = (ROOT / "Caddyfile").read_text()
    assert caddyfile.count("tls {$CADDY_TLS:internal}") == 3
    assert "tls internal" not in caddyfile
    assert "- CADDY_TLS=${CADDY_TLS:-internal}" in (ROOT / "docker-compose.yml").read_text()
