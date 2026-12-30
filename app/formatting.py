"""Shared display formatting for templates (ROADMAP UI-12).

Templates formatted money by hand in ~160 places with
``${{ "{:,.2f}".format(x) }}``, which renders a negative as ``$-1,234.56``.
The ``money`` filter puts the sign first: ``-$1,234.56``.
"""
from decimal import Decimal, InvalidOperation

DASH = "\u2014"


def money(value, places: int = 2, sign: bool = False) -> str:
    """``1234.5`` → ``$1,234.50``; ``-1234.5`` → ``-$1,234.50``.

    ``places=0`` rounds to whole dollars. ``sign=True`` adds ``+`` to positive
    amounts (for changes). ``None`` (or anything not a number) shows an em dash.
    """
    if value is None or isinstance(value, bool):
        return DASH
    try:
        number = Decimal(str(value))
    except (InvalidOperation, ValueError, TypeError):
        return DASH
    if not number.is_finite():
        return DASH
    text = f"{abs(number):,.{int(places)}f}"
    # A tiny negative that rounds to zero shows as $0, not -$0.
    negative = number < 0 and any(ch not in "0.," for ch in text)
    prefix = "-" if negative else ("+" if sign and number > 0 and any(ch not in "0.," for ch in text) else "")
    return f"{prefix}${text}"
