"""Names inside inline chart scripts are JSON-encoded (ROADMAP B-8).

They were written as '{{ name }}': HTML escaping inside a JavaScript string,
so "Kid's Stuff" showed as "Kid&#39;s Stuff" and a backslash or line break in
a category name or ticker broke the chart script.
"""
import json
import re
from pathlib import Path

import pytest

from app.template_utils import Jinja2Templates

TEMPLATES = Jinja2Templates(directory="app/templates")
NASTY = ["Kid's Stuff", 'Say "hi"', "Back\\slash", "A & B", "</script><script>alert(1)</script>", "Line\nbreak"]


def labels(html: str) -> list[str]:
    match = re.search(r"labels: (\[.*?\]),\n", html, re.S)
    assert match, html
    return json.loads(match.group(1))


def render(name: str, **context) -> str:
    return TEMPLATES.get_template(name).render(**context)


@pytest.mark.parametrize("template, key, context_name", [
    ("investments/partials/scripts_class_chart.html", "label", "class_breakdown"),
    ("investments/partials/scripts_ticker_chart.html", "ticker", "ticker_breakdown"),
])
def test_investment_chart_labels(template, key, context_name):
    items = [{key: n, "amount": 1} for n in NASTY]
    html = render(template, **{context_name: items})
    assert labels(html) == NASTY
    assert "</script><script>" not in html


# Values the app itself formats as dates or numbers may stay quoted.
ALLOWED_QUOTED = re.compile(r"^(?:b|v|point)\.(?:date|full_date|x)$")


def test_no_user_text_is_quoted_inside_inline_scripts():
    """Guard: '{{ value }}' inside a <script> must be |tojson instead."""
    offenders = []
    for path in Path("app/templates").rglob("*.html"):
        text = path.read_text()
        for script in re.findall(r"<script\b[^>]*>(.*?)</script>", text, re.S):
            for expr in re.findall(r"""['"]\{\{\s*([^}]*?)\s*\}\}['"]""", script):
                if "|tojson" in expr or ALLOWED_QUOTED.search(expr):
                    continue
                offenders.append(f"{path}: {expr}")
    assert not offenders, "Use |tojson for these values:\n" + "\n".join(offenders)
