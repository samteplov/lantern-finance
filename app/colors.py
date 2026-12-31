"""Category colours: user data shown inside ``style=""`` attributes.

Autoescaping keeps a value inside the attribute, but not out of the CSS: a
saved colour such as ``red;background:url(https://…)`` added CSS (an outside
request on every page view). Saves accept only ``#rrggbb``, the format the
colour picker sends; anything else already stored renders as a neutral grey.
"""
import re

from app import brand

HEX_COLOR = re.compile(r"#[0-9a-fA-F]{6}")
FALLBACK_COLOR = brand.NEUTRAL


COLOR_ERROR = "Colour must be a hex colour such as #5b8fd6."


def clean_color(value: str | None) -> str | None:
    """The colour as ``#rrggbb``, or None if it isn't one (show ``COLOR_ERROR``)."""
    text = (value or "").strip()
    return text if HEX_COLOR.fullmatch(text) else None


def safe_color(value) -> str:
    """For templates: the stored colour, or the fallback if it isn't ``#rrggbb``."""
    text = str(value or "").strip()
    return text if HEX_COLOR.fullmatch(text) else FALLBACK_COLOR
