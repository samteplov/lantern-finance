"""Security regressions use mock HTTP only; never connect to a bank."""
import re
import base64
import csv
import io
from datetime import date
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest

from app.csv_utils import spreadsheet_text
from app.services import simplefin
from app.services.simplefin import SimpleFINClient, validate_simplefin_url


CLAIM = "https://bridge.simplefin.org/simplefin/claim/test-token"
ACCESS = "https://test-user:test-password@bridge.simplefin.org/simplefin"


def token(url):
    return base64.b64encode(url.encode()).decode()


@pytest.fixture
def mock_http(monkeypatch):
    real_client = httpx.AsyncClient
    calls = []

    def install(handler):
        def factory(**kwargs):
            assert kwargs["follow_redirects"] is False
            assert kwargs["trust_env"] is False
            def dispatch(request):
                calls.append(request)
                return handler(request)
            return real_client(transport=httpx.MockTransport(dispatch), **kwargs)
        monkeypatch.setattr(simplefin.httpx, "AsyncClient", factory)
        return calls
    return install


@pytest.mark.parametrize("url", [
    "http://bridge.simplefin.org/simplefin/claim/x",
    "https://localhost/claim", "https://127.0.0.1/claim",
    "https://[::1]/claim", "https://169.254.169.254/claim",
    "https://docker-socket-proxy:2375/containers/json",
    "https://bridge.simplefin.org.evil.example/claim",
    "https://beta-bridge.simplefin.org.evil.example/claim",
    "https://evil.beta-bridge.simplefin.org/claim",
    "http://beta-bridge.simplefin.org/claim",
    "https://beta-bridge.simplefin.org:8443/claim",
    "https://evil.example/bridge.simplefin.org/claim",
    "https://bridge.simplefin.org@evil.example/claim",
    "https://bridge.simplefin.org:8443/claim",
    "https://bridge.simplefin.org./claim",
    "https://bridge.simplefin.org\\@evil.example/claim",
    "https://bridge.simplefin.org/claim\n",
    "https://bridge.simplefin.org/claim#fragment",
    "https://bridge.simplefin.org/claim?redirect=http://localhost",
    "file:///etc/passwd", "//bridge.simplefin.org/claim",
    "https://secret:password@bridge.simplefin.org/claim",
])
@pytest.mark.asyncio
async def test_invalid_claim_never_makes_request(mock_http, url):
    calls = mock_http(lambda request: pytest.fail("Unsafe URL reached the network"))
    with pytest.raises(ValueError):
        await SimpleFINClient.claim_access_url(token(url))
    assert calls == []


@pytest.mark.parametrize("bad_token", ["%%%", "", "a", "////"])
@pytest.mark.asyncio
async def test_invalid_setup_token(mock_http, bad_token):
    calls = mock_http(lambda request: pytest.fail("Bad token reached the network"))
    with pytest.raises(ValueError):
        await SimpleFINClient.claim_access_url(bad_token)
    assert calls == []


@pytest.mark.parametrize("url", [
    "https://u:p@127.0.0.1/simplefin",
    "https://u:p@evil.example/simplefin",
    "https://u:p@beta-bridge.simplefin.org.evil.example/simplefin",
    "http://u:p@beta-bridge.simplefin.org/simplefin",
    "https://u:p@beta-bridge.simplefin.org:8080/simplefin",
    "http://u:p@bridge.simplefin.org/simplefin",
    "https://u:p@bridge.simplefin.org:8080/simplefin",
    "https://bridge.simplefin.org/simplefin",  # missing credentials
])
@pytest.mark.asyncio
async def test_returned_and_stored_access_urls_are_validated(mock_http, url):
    calls = mock_http(lambda request: httpx.Response(200, text=url))
    with pytest.raises(ValueError):
        await SimpleFINClient.claim_access_url(token(CLAIM))
    assert len(calls) == 1
    with pytest.raises(ValueError):
        await SimpleFINClient(url).fetch_accounts()
    assert len(calls) == 1


@pytest.mark.parametrize("status", [301, 302, 303, 307, 308])
@pytest.mark.asyncio
async def test_redirects_are_not_followed(mock_http, status):
    calls = mock_http(lambda request: httpx.Response(status, headers={"Location": "http://127.0.0.1/"}))
    with pytest.raises(httpx.HTTPStatusError):
        await SimpleFINClient.claim_access_url(token(CLAIM))
    assert len(calls) == 1
    with pytest.raises(httpx.HTTPStatusError):
        await SimpleFINClient(ACCESS).fetch_accounts()
    assert len(calls) == 2


@pytest.mark.parametrize("claim_host", ["bridge.simplefin.org", "beta-bridge.simplefin.org"])
@pytest.mark.parametrize("access_host", ["bridge.simplefin.org", "beta-bridge.simplefin.org"])
@pytest.mark.asyncio
async def test_valid_claim_and_fetch_keep_credentials_out_of_url(mock_http, claim_host, access_host):
    claim_url = f"https://{claim_host}/simplefin/claim/test-token"
    access_url = f"https://test-user:test-password@{access_host}/simplefin"
    def handler(request):
        if request.method == "POST":
            assert str(request.url) == claim_url
            assert "authorization" not in request.headers
            return httpx.Response(200, text=access_url + "\n")
        assert str(request.url) == f"https://{access_host}/simplefin/accounts"
        assert request.headers["authorization"] == "Basic " + base64.b64encode(b"test-user:test-password").decode()
        return httpx.Response(200, json={"accounts": []})
    calls = mock_http(handler)
    access = await SimpleFINClient.claim_access_url(token(claim_url))
    assert access == access_url
    assert await SimpleFINClient(access).fetch_accounts() == []
    assert len(calls) == 2


def test_url_validation_errors_do_not_expose_credentials():
    secret_url = "https://private-user:private-password@evil.example/simplefin"
    with pytest.raises(ValueError) as exc:
        validate_simplefin_url(secret_url, access=True)
    assert "private-user" not in str(exc.value)
    assert "private-password" not in str(exc.value)


@pytest.mark.parametrize("value", [
    "=1+1", "+SUM(A1:A2)", "-1+2", "@SUM(A1:A2)",
    "  =1+1", "\t=1+1", "\r=1+1", "\n=1+1", "\ufeff=1+1",
    "\u200b=1+1", "＝1+1", "＋1+1", "－1+1", "＠SUM(A1:A2)",
    '=HYPERLINK("https://example.invalid","click")',
])
def test_csv_formula_text_is_literal(value):
    assert spreadsheet_text(value) == "'" + value


@pytest.mark.parametrize("value", ["Grocery store", "A, B", 'A "quoted" name', "A\nB", "", None])
def test_csv_ordinary_text_is_preserved(value):
    assert spreadsheet_text(value) == (value or "")


@pytest.mark.asyncio
async def test_export_sanitizes_every_text_column_but_preserves_amount():
    from app.routers.reports import export_transactions

    transaction = SimpleNamespace(
        date=date(2026, 9, 20), display_description='=HYPERLINK("https://example.invalid","x")',
        amount=Decimal("-42.50"), is_transfer=False, is_hidden=False,
    )
    db = AsyncMock()
    db.execute.return_value = [(transaction, "+account", "\t@category", True)]
    response = await export_transactions(db)
    chunks = [chunk async for chunk in response.body_iterator]
    content = "".join(chunk.decode() if isinstance(chunk, bytes) else chunk for chunk in chunks)
    rows = list(csv.reader(io.StringIO(content)))
    assert len(rows) == 2
    assert len(rows[1]) == 8
    assert rows[1] == ["2026-09-20", "'+account", "'" + transaction.display_description,
                       "-42.50", "'\t@category", "No", "No", "Yes"]


def test_no_external_executable_assets_in_templates():
    from html.parser import HTMLParser

    root = Path(__file__).resolve().parents[1]
    class Assets(HTMLParser):
        def handle_starttag(self, tag, attrs):
            attrs = dict(attrs)
            url = attrs.get("src") if tag == "script" else attrs.get("href") if tag == "link" else None
            if url:
                assert url.startswith("/static/"), url
                assert (root / "app" / url.lstrip("/")).is_file(), url
    static_url = re.compile(r"""\{\{\s*static_url\(\s*['"]([^'"]+)['"]\s*\)\s*\}\}""")
    for template in (root / "app/templates").rglob("*.html"):
        # {{ static_url('js/x.js') }} renders as /static/js/x.js?v=<hash> (PERF-7).
        Assets().feed(static_url.sub(lambda m: "/static/" + m.group(1), template.read_text()))


def test_vendored_asset_checksums():
    import hashlib
    import json

    root = Path(__file__).resolve().parents[1]
    vendor = root / "app/static/vendor"
    manifest = json.loads((vendor / "manifest.json").read_text())
    assert manifest["packages"] == json.loads((root / "package.json").read_text())["devDependencies"]
    for name, checksum in manifest["sha256"].items():
        assert hashlib.sha256((vendor / name).read_bytes()).hexdigest() == checksum


def test_monitoring_dashboards_require_https_proxy_and_dozzle_auth():
    import yaml

    root = Path(__file__).resolve().parents[1]
    compose = yaml.safe_load((root / "docker-compose.yml").read_text())
    for service in ("dozzle", "uptime-kuma"):
        assert not compose["services"][service].get("ports")
    assert {"3001:3001", "8081:8081"} <= set(compose["services"]["caddy"]["ports"])
    dozzle = compose["services"]["dozzle"]
    assert "DOZZLE_AUTH_PROVIDER=simple" in dozzle["environment"]
    assert "DOZZLE_REMOTE_HOST=tcp://docker-socket-proxy:2375" in dozzle["environment"]
    assert "DOZZLE_ENABLE_ACTIONS=false" in dozzle["environment"]
    assert "DOZZLE_ENABLE_SHELL=false" in dozzle["environment"]
    assert "DOZZLE_IMAGE_CHECK_MODE=off" in dozzle["environment"]
    users = next(v for v in dozzle["volumes"] if isinstance(v, dict) and v["target"] == "/data/users.yml")
    assert users["read_only"] is True
    assert users["bind"]["create_host_path"] is False
    assert compose["services"]["uptime-kuma"]["volumes"] == ["uptime_kuma_data:/app/data"]
    caddy = (root / "Caddyfile").read_text()
    for port, backend in [(8081, "dozzle:8080"), (3001, "uptime-kuma:3001")]:
        assert f"https://{{$APP_HOST:mini}}:{port}" in caddy
        assert f"reverse_proxy {backend}" in caddy
    assert caddy.count("tls {$CADDY_TLS:internal}") == 3  # the internal CA unless CADDY_TLS is set


def test_docker_api_proxy_is_reachable_only_from_the_dashboards():
    """The proxy's inspect API shows every container's environment, secrets
    included: only uptime-kuma and dozzle may reach it (security review 12-31)."""
    import yaml
    compose = yaml.safe_load((Path(__file__).resolve().parents[1] / "docker-compose.yml").read_text())
    services = compose["services"]
    assert services["docker-socket-proxy"]["networks"] == ["docker-api"]
    assert compose["networks"]["docker-api"]["internal"] is True
    on_api = {name for name, svc in services.items() if "docker-api" in (svc.get("networks") or [])}
    assert on_api == {"docker-socket-proxy", "uptime-kuma", "dozzle"}
    for name in ("uptime-kuma", "dozzle"):   # still reachable through Caddy
        assert "default" in services[name]["networks"]
