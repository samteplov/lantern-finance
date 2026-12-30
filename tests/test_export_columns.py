"""The CSV export marks rows the app's totals leave out (ROADMAP B-21).

The export has always included hidden transactions and transactions in
disabled accounts, with nothing to tell them apart, so a spreadsheet sum
didn't match the app. Two columns are added at the end; the first six are
unchanged and nothing is removed.
"""
import csv
import io

from tests.test_page_smoke import client, smoke_app  # noqa: F401

HEADER = ["Date", "Account", "Description", "Amount", "Category", "Is Transfer", "Hidden", "Account Active"]


def export(client, query=""):  # noqa: F811
    response = client.get(f"/reports/export/transactions{query}")
    assert response.status_code == 200
    return list(csv.reader(io.StringIO(response.text)))


def by_description(rows):
    return {row[2]: row for row in rows[1:]}


def test_header_keeps_the_old_columns_first(client):  # noqa: F811
    assert export(client)[0] == HEADER


def test_hidden_and_disabled_rows_are_marked(client):  # noqa: F811
    rows = by_description(export(client))
    assert rows["Hidden purchase"][6:] == ["Yes", "Yes"]
    assert rows["Old card purchase"][6:] == ["No", "No"]
    assert rows["Farmers Market"][6:] == ["No", "Yes"]
    assert rows["Farmers Market"][:6][3] == "-84.12"


def test_every_row_is_still_exported(client):  # noqa: F811
    rows = export(client)
    assert all(len(row) == len(HEADER) for row in rows)
    descriptions = {row[2] for row in rows[1:]}
    assert {"Hidden purchase", "Old card purchase", "Farmers Market"} <= descriptions
