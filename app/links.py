"""User-entered links (payment pages, listing URLs) are http(s) only (ROADMAP B-9).

``payment_url`` and ``zillow_url`` were saved as typed and rendered as
``<a href>``, so ``javascript:alert(1)`` became a clickable script. New values
are validated on save; ``safe_href`` also guards anything already stored.
"""
from urllib.parse import urlsplit

MAX_LINK_LENGTH = 1000  # accounts.payment_url is String(1000)


def safe_href(url: str | None) -> str:
    """``url`` if it is an absolute http(s) link, else "" (render nothing)."""
    if not url:
        return ""
    value = str(url).strip()
    try:
        parts = urlsplit(value)
    except ValueError:
        return ""
    if parts.scheme.lower() not in ("http", "https") or not parts.netloc:
        return ""
    return value


def clean_link(raw: str | None, field_name: str) -> str | None:
    """A submitted link: None when blank, else a validated http(s) URL.

    Raises ValueError with a user-facing message otherwise.
    """
    value = (raw or "").strip()
    if not value:
        return None
    if len(value) > MAX_LINK_LENGTH:
        raise ValueError(f"{field_name} must be {MAX_LINK_LENGTH} characters or fewer.")
    if not safe_href(value):
        raise ValueError(f"{field_name} must start with https:// or http://.")
    return value
