"""Accessibility and phone layout checks (ROADMAP UI-15, UI-17).

Every form control needs a name a screen reader can announce: an aria-label,
a <label for=...>, or a wrapping <label>. DaisyUI's ``<label class="label">``
above a control isn't tied to it, so those controls carry an aria-label.
"""
import pathlib
import re

from tests.seed_data import IDS
from tests.test_page_smoke import client, smoke_app  # noqa: F401 (fixtures)


def unnamed_controls():
    found = []
    for path in sorted(pathlib.Path("app/templates").rglob("*.html")):
        text = path.read_text()
        label_for = set(re.findall(r'<label[^>]*\bfor="([^"]+)"', text))
        for match in re.finditer(r"<(input|select|textarea)\b([^>]*)>", text, re.S):
            attrs = match.group(2)
            if re.search(r'type="(hidden|submit|button)"', attrs) or "aria-label" in attrs:
                continue
            control_id = re.search(r'\bid="([^"]+)"', attrs)
            if control_id and control_id.group(1) in label_for:
                continue
            before = text[:match.start()]
            if before.rfind("<label") > before.rfind("</label>"):
                continue  # inside a <label>
            found.append(f"{path}:{before.count(chr(10)) + 1}")
    return found


def test_every_form_control_has_an_accessible_name():
    assert unnamed_controls() == []


def test_icon_only_buttons_and_links_have_names():
    found = []
    for path in sorted(pathlib.Path("app/templates").rglob("*.html")):
        text = path.read_text()
        for match in re.finditer(r"<(button|a)\b([^>]*)>(.*?)</\1>", text, re.S):
            body = re.sub(r"<svg.*?</svg>|<span[^>]*htmx-indicator[^>]*></span>|<[^>]+>|\{#.*?#\}", "",
                          match.group(3), flags=re.S).strip()
            if not body and "aria-label" not in match.group(2):
                found.append(f"{path}:{text[:match.start()].count(chr(10)) + 1}")
    assert found == []


def test_ui15_accounts_table_keeps_key_facts_on_phones(client):  # noqa: F811
    html = client.get("/accounts").text
    assert '<th class="hidden md:table-cell">Type</th>' in html
    assert '<th class="hidden lg:table-cell">Sync</th>' in html
    row = re.search(rf'<tr id="account-{IDS["old_card"]}".*?</tr>', html, re.S).group(0)
    # Shown until lg, where Status/Sync get their own columns (tablets included).
    phone_line = re.search(r'<div class="text-xs text-base-content/60 lg:hidden">(.*?)</div>', row, re.S).group(1)
    assert "Inactive" in phone_line


def test_ui15_transactions_show_account_and_category_under_the_description(client):  # noqa: F811
    html = client.get("/transactions").text
    row = re.search(rf'<tr id="txn-{IDS["txn_spend"]}".*?</tr>', html, re.S).group(0)
    assert re.search(r'md:hidden">\s*Checking · Groceries\s*</div>', row)
    assert '<td class="hidden md:table-cell">Checking</td>' in row
    assert 'aria-label="Select Farmers Market"' in row


def test_ui15_payments_has_a_phone_agenda(client):  # noqa: F811
    html = client.get("/payments").text
    assert '<ul class="md:hidden divide-y divide-base-300"' in html
    assert '<div class="hidden md:block">' in html


def test_sync_tooltips_use_local_time(client):  # noqa: F811
    assert " UTC\"" not in client.get("/accounts").text
