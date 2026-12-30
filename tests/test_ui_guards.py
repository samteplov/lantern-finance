"""Template guards for small UI bugs.

UI-8: long-running buttons could be clicked again while their request ran,
starting a second sync or price refresh. UI-29: `hover:bg-primary/8` was never
compiled, because Tailwind 3's opacity scale has no 8, so the hover did nothing.
"""
import re
from pathlib import Path

TEMPLATES = Path("app/templates")

LONG_RUNNING = [
    "/settings/sync",
    "/holdings/refresh-all",
    "/holdings/account/{{ account.id }}/refresh-all",
    "/categories/recategorize-all",
    "/holdings/{{ holding.id }}/refresh-price",
]


def buttons_posting_to(path):
    for template in TEMPLATES.rglob("*.html"):
        text = template.read_text()
        for match in re.finditer(r"<button\b[^>]*>", text, re.S):
            if f'hx-post="{path}"' in match.group(0):
                yield template, match.group(0)


def test_long_running_buttons_disable_themselves():
    found = 0
    for path in LONG_RUNNING:
        for template, button in buttons_posting_to(path):
            found += 1
            assert 'hx-disabled-elt="this"' in button, f"{template}: {path}"
    assert found >= 7  # three Sync Now, two Refresh Prices, Re-apply Rules, per-holding refresh


# Tailwind 3's default opacity scale (frontend/tailwind.config.cjs doesn't extend it).
OPACITY_STEPS = {0, 5, 10, 15, 20, 25, 30, 35, 40, 45, 50, 55, 60, 65, 70, 75, 80, 85, 90, 95, 100}
COLOR_OPACITY = re.compile(
    r"(?<![\w-])(?:[a-z-]+:)*(?:bg|text|border|ring|outline|from|via|to|fill|stroke|divide|placeholder|shadow)"
    r"-[a-z]+(?:-[a-z0-9]+)*/(\d+)(?![\w/])"
)


def test_color_opacity_modifiers_exist_in_tailwind():
    bad = []
    for template in TEMPLATES.rglob("*.html"):
        for match in COLOR_OPACITY.finditer(template.read_text()):
            if int(match.group(1)) not in OPACITY_STEPS:
                bad.append(f"{template}: {match.group(0)}")
    assert not bad, "Tailwind won't generate these; use a step from its opacity scale:\n" + "\n".join(bad)


def test_payments_hover_class_is_compiled():
    css = Path("app/static/vendor/tailwind.css").read_text()
    assert r".hover\:bg-primary\/10:hover" in css
