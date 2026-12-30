"""Export everything (ROADMAP ENG-7) and the app version."""
import csv
import io
import json
import re
import zipfile
from pathlib import Path

from app.version import __version__
from tests.seed_data import IDS
from tests.test_page_smoke import client, smoke_app  # noqa: F401 (fixtures)
from tests.test_ui_quick_wins_v02 import connect_simplefin

REPO = Path(__file__).resolve().parent.parent


def test_version_matches_pyproject():
    pyproject = (REPO / "pyproject.toml").read_text()
    assert re.search(r'^version = "([^"]+)"', pyproject, re.M).group(1) == __version__


def _export(client):  # noqa: F811
    response = client.get("/settings/export")
    assert response.status_code == 200
    assert response.headers["content-type"] == "application/zip"
    assert response.headers["content-disposition"].startswith('attachment; filename="lantern-export-')
    assert response.headers["cache-control"] == "no-store"
    return zipfile.ZipFile(io.BytesIO(response.content))


def test_export_has_every_table_receipts_and_a_manifest(client):  # noqa: F811
    from app.database import Base

    archive = _export(client)
    names = set(archive.namelist())
    for table in Base.metadata.tables:
        assert f"data/{table}.json" in names and f"csv/{table}.csv" in names
    manifest = json.loads(archive.read("manifest.json"))
    assert manifest["app_version"] == __version__
    assert manifest["tables"]["transactions"] == len(json.loads(archive.read("data/transactions.json")))
    assert manifest["receipt_files"] == 1
    receipt = [n for n in names if n.startswith("receipts/")]
    assert receipt == [f"receipts/{IDS['property']}/{IDS['txn_rent']}/{IDS['receipt']}-lease.pdf"]
    assert archive.read(receipt[0]) == b"%PDF-1.4 smoke"


def test_export_is_lossless_json_and_safe_csv(client):  # noqa: F811
    archive = _export(client)
    rows = {r["id"]: r for r in json.loads(archive.read("data/transactions.json"))}
    spend = rows[str(IDS["txn_spend"])]
    assert spend["amount"] == "-84.12" and spend["description"] == "Farmers Market"
    # Receipt bytes aren't in the table data.
    receipts = json.loads(archive.read("data/property_receipts.json"))
    assert receipts and "content" not in receipts[0]
    reader = {r["id"]: r for r in csv.DictReader(io.StringIO(archive.read("csv/transactions.csv").decode()))}
    assert all(not (row["description"] or " ")[0] in "=+-@" for row in reader.values())
    assert reader[str(IDS["txn_spend"])]["amount"] == "-84.12"  # numbers stay numbers


def test_export_leaves_out_the_simplefin_credential(client):  # noqa: F811
    connect_simplefin(client)
    archive = _export(client)
    settings = json.loads(archive.read("data/app_settings.json"))
    assert "simplefin_access_url" not in {row["key"] for row in settings}
    assert b"not-a-real-token" not in b"".join(archive.read(n) for n in archive.namelist())


def test_settings_links_the_export_and_shows_the_version(client):  # noqa: F811
    page = client.get("/settings/").text
    assert 'href="/settings/export"' in page and f"Version {__version__}" in page


def test_settings_shows_the_build(client, monkeypatch):  # noqa: F811
    import app.routers.settings as settings_router

    monkeypatch.setattr(settings_router, "BUILD", "v0.2.0-3-gabc1234")
    assert "(build v0.2.0-3-gabc1234)" in client.get("/settings/").text
    monkeypatch.setattr(settings_router, "BUILD", "dev")
    assert "(build" not in client.get("/settings/").text


def test_production_compose_runs_baked_code():
    """ENG-12: no host code and no --reload outside docker-compose.dev.yml."""
    compose = "\n".join(line for line in (REPO / "docker-compose.yml").read_text().splitlines()
                         if not line.lstrip().startswith("#"))
    assert "./app:/app/app" not in compose and "--reload" not in compose
    assert compose.count("image: finance-tracker:${APP_VERSION:-current}") == 3
    assert not (REPO / "docker-compose.override.yml").exists()
    dev = (REPO / "docker-compose.dev.yml").read_text()
    assert "./app:/app/app" in dev and "--reload" in dev
