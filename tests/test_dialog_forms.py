"""Edit dialogs close only after a successful save (ROADMAP P0-7).

The Save buttons closed the dialog in onclick before the request ran, so a
validation error discarded the input; the account form also used hx-swap="none"
and threw away the updated row the server sent back. The behavior lives in
app/static/js/dialog-forms.js (tests/dialog-forms.test.cjs); this checks the
templates are wired to it.
"""
import re

import pytest

from tests.seed_data import IDS
from tests.test_page_smoke import client, smoke_app  # noqa: F401  (fixtures)

SUBMIT_CLOSES_DIALOG = re.compile(r'type="submit"[^>]*onclick="[^"]*\.close\(\)')


@pytest.mark.parametrize("url", ["/accounts/{checking}/edit", "/categories/{groceries}/edit", "/categories/new"])
def test_dialog_form_waits_for_the_save(client, url):  # noqa: F811
    html = client.get(url.format(**IDS)).text
    assert "data-dialog-form" in html
    assert "data-dialog-form-error" in html
    assert not SUBMIT_CLOSES_DIALOG.search(html)


def test_account_form_swaps_in_the_updated_row(client):  # noqa: F811
    html = client.get(f"/accounts/{IDS['checking']}/edit").text
    assert f'hx-target="#account-{IDS["checking"]}"' in html
    assert 'hx-swap="outerHTML"' in html
    # The response it swaps in is the row partial with the same id.
    row = client.put(f"/accounts/{IDS['checking']}", headers={"Origin": "https://testserver"},
                     data={"name": "Checking", "account_type": "checking", "is_asset": "true",
                           "is_active": "true", "show_transactions": "true", "is_liquid": "true"})
    assert row.status_code == 200, row.text[:300]
    assert f'<tr id="account-{IDS["checking"]}"' in row.text


def test_dialog_script_is_loaded_on_every_page(client):  # noqa: F811
    assert re.search(r'<script src="/static/js/dialog-forms\.js\?v=[0-9a-f]{12}"></script>',
                     client.get("/accounts/").text)
