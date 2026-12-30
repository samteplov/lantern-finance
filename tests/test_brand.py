"""Lantern's Harbor palette: one set of chart colours on both sides, and no
stray hard-coded colours creeping back into pages and scripts."""
import re
from pathlib import Path

from app import brand
from tests.test_page_smoke import client, smoke_app  # noqa: F401 (fixtures)

ROOT = Path(__file__).resolve().parent.parent
JS = ROOT / "app/static/js/brand-colors.js"
HEX = re.compile(r"#[0-9a-fA-F]{6}\b|rgba?\(")

# Files allowed to spell out a colour, and why.
ALLOWED = {
    "app/static/js/brand-colors.js": "the palette itself",
    "app/static/js/chart-theme.js": "fallbacks when the theme's CSS colours can't be read",
    "app/templates/categories/partials/form.html": "default for a new category's colour picker (user data)",
}


def _js_value(name):
    match = re.search(rf"\b{name}: '(#[0-9a-f]{{6}})'", JS.read_text())
    assert match, name
    return match.group(1)


def test_python_and_js_palettes_match():
    named = re.findall(r"^\s+(\w+): '#[0-9a-f]{6}'", JS.read_text(), re.M)
    assert len(named) >= 12
    for name in named:
        assert _js_value(name) == getattr(brand, name.upper()), name
    js_series = re.search(r"series: \[([^\]]*)\]", JS.read_text()).group(1)
    assert tuple(re.findall(r"#[0-9a-f]{6}", js_series)) == brand.SERIES


def test_no_hard_coded_colours_outside_the_palette():
    offenders = []
    for folder, pattern in (("app/templates", "*.html"), ("app/static/js", "*.js")):
        for path in sorted((ROOT / folder).rglob(pattern)):
            rel = path.relative_to(ROOT).as_posix()
            if rel in ALLOWED:
                continue
            for number, line in enumerate(path.read_text().splitlines(), 1):
                if HEX.search(line):
                    offenders.append(f"{rel}:{number}: {line.strip()}")
    assert not offenders, "use LanternColors (brand-colors.js) instead:\n" + "\n".join(offenders)


def test_base_page_loads_the_palette_before_page_scripts():
    base = (ROOT / "app/templates/base.html").read_text()
    assert base.index("js/brand-colors.js") < base.index("{% block chart_scripts")


def test_pages_carry_the_lantern_name_and_logo(smoke_app):  # noqa: F811
    from fastapi.testclient import TestClient

    from app.config import get_settings
    get_settings.cache_clear()
    web = TestClient(smoke_app, base_url="https://testserver")
    login = web.get("/login").text
    assert "<title>Sign in - Lantern</title>" in login
    assert 'class="h-12 w-12 flex-none text-base-content"' in login     # the logo
    assert "Finance Tracker" not in login
    get_settings.cache_clear()


def test_no_template_names_the_old_product():
    stale = [p.relative_to(ROOT).as_posix() for p in (ROOT / "app/templates").rglob("*.html")
             if "Finance Tracker" in p.read_text()]
    assert not stale
    titles = [p for p in (ROOT / "app/templates").rglob("*.html") if "{% block title %}" in p.read_text()]
    assert titles and all("{{ app_name }}" in p.read_text() for p in titles)


def test_signed_in_pages_show_the_logo_and_name(client):  # noqa: F811
    page = client.get("/settings").text
    assert "<title>Settings - Lantern</title>" in page
    assert page.count('viewBox="0 0 64 64"') >= 2      # navbar and sidebar logos
    assert "Configure Lantern" in page


def test_generic_series_has_no_income_or_debt_colours():
    """A pie of accounts or holdings mustn't paint a slice in income green or debt red."""
    assert brand.GOOD not in brand.SERIES and brand.BAD not in brand.SERIES
    assert len(set(brand.SERIES)) == len(brand.SERIES) == 10


def test_default_categories_use_the_palette():
    from app.services.categorizer import DEFAULT_CATEGORIES
    palette = {v for k, v in vars(brand).items() if k.isupper() and isinstance(v, str) and v.startswith("#")}
    assert all(c["color"] in palette for c in DEFAULT_CATEGORIES)
