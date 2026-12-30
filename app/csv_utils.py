import unicodedata


def spreadsheet_text(value: str | None) -> str:
    """Neutralize formula-like CSV text; never apply this to numeric columns.

    csv.writer handles cell boundaries/quotes. The apostrophe makes risky text
    literal in spreadsheet imports. Check past leading whitespace and invisible
    formatting characters, including compatibility forms of formula prefixes.
    """
    value = value or ""
    normalized = unicodedata.normalize("NFKC", value)
    probe = normalized.lstrip()
    while probe and unicodedata.category(probe[0]) in {"Cc", "Cf"}:
        probe = probe[1:].lstrip()
    if (probe.startswith(("=", "+", "-", "@"))
            or (value and unicodedata.category(value[0]) in {"Cc", "Cf"})):
        return "'" + value
    return value
