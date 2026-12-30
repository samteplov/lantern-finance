"""Static files are linked with a content version and cached accordingly (ROADMAP PERF-7).

Without Cache-Control, browsers guessed how long to keep the 259 KB of Chart.js
and the Tailwind CSS. Versioned URLs (``?v=<hash>``) may now be cached for a
year, because a changed file gets a new URL; unversioned ones revalidate.
"""
import os
import re
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import static_files
from app.static_files import IMMUTABLE, REVALIDATE, static_url
from tests.test_page_smoke import client, smoke_app  # noqa: F401  (fixtures)

ROOT = Path(__file__).resolve().parents[1]


def test_static_url_has_a_content_version():
    url = static_url("js/theme.js")
    assert re.fullmatch(r"/static/js/theme\.js\?v=[0-9a-f]{12}", url)
    assert static_url("/js/theme.js") == url  # a leading slash is tolerated


def test_static_url_changes_when_the_file_changes(tmp_path, monkeypatch):
    monkeypatch.setattr(static_files, "STATIC_DIR", tmp_path)
    monkeypatch.setattr(static_files, "_versions", {})
    asset = tmp_path / "app.js"
    asset.write_text("one")
    first = static_url("app.js")
    assert static_url("app.js") == first
    asset.write_text("two!")
    later = time.time() + 5
    os.utime(asset, (later, later))
    assert static_url("app.js") != first


def test_missing_file_gets_a_plain_url():
    assert static_url("js/does-not-exist.js") == "/static/js/does-not-exist.js"


def test_every_template_asset_uses_static_url():
    raw = re.compile(r'\b(?:src|href)="/static/')
    offenders = [str(t.relative_to(ROOT)) for t in (ROOT / "app/templates").rglob("*.html")
                 if raw.search(t.read_text())]
    assert not offenders, f"link static files with {{{{ static_url('...') }}}}: {offenders}"


def test_rendered_pages_link_versioned_assets(client):  # noqa: F811
    html = client.get("/accounts/").text
    assert re.search(r'src="/static/vendor/htmx\.min\.js\?v=[0-9a-f]{12}"', html)
    assert re.search(r'href="/static/vendor/tailwind\.css\?v=[0-9a-f]{12}"', html)
    login = TestClient(client.app, base_url="https://testserver").get("/login").text
    assert re.search(r'href="/static/vendor/tailwind\.css\?v=[0-9a-f]{12}"', login)


@pytest.mark.parametrize("versioned, expected", [(True, IMMUTABLE), (False, REVALIDATE)])
def test_static_cache_headers(client, versioned, expected):  # noqa: F811
    url = static_url("vendor/htmx.min.js") if versioned else "/static/vendor/htmx.min.js"
    response = client.get(url)
    assert response.status_code == 200
    assert response.headers["cache-control"] == expected
    # Revalidation still works: the ETag gives a 304 with the same policy.
    again = client.get(url, headers={"If-None-Match": response.headers["etag"]})
    assert again.status_code == 304
    assert again.headers["cache-control"] == expected


def test_caddy_compresses_the_app():
    caddyfile = (ROOT / "Caddyfile").read_text()
    app_block = re.split(r"^}\s*$", caddyfile, maxsplit=1, flags=re.M)[0]  # first site block
    assert "reverse_proxy app:8000" in app_block
    assert re.search(r"^\s*encode\s+zstd\s+gzip\s*$", app_block, re.M)


def test_dashboard_marks_liabilities_sparkline_inverted():
    """UI-20: the liabilities trend line is drawn red when debt grows."""
    text = Path("app/templates/dashboard.html").read_text()
    liabilities = [line for line in text.splitlines() if "liabilities_sparkline|tojson" in line]
    assert liabilities and all('data-invert="true"' in line for line in liabilities)
    others = [line for line in text.splitlines() if 'class="sparkline' in line and "liabilities" not in line]
    assert others and not any("data-invert" in line for line in others)
    assert "static_url('js/sparkline.js')" in text
    assert "function renderSparkline" not in text
