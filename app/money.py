from decimal import Decimal, InvalidOperation

# Matches the Numeric(12, 2) columns used for amounts and balances.
_MAX_ABS = Decimal("10000000000")  # 10^10
_CENT = Decimal("0.01")


def parse_money(raw: str | None, field_name: str = "Amount") -> Decimal:
    """Parse a user-entered money value into a finite, column-safe Decimal.

    Decimal() happily accepts "nan" and "Infinity". Postgres stores NaN in a
    numeric column and hands it back, after which any ``< 0`` comparison
    raises InvalidOperation and takes down every page that aggregates it.
    Raises ValueError with a user-facing message on bad input.
    """
    value = (raw or "").replace(",", "").replace("$", "").strip()
    if not value:
        raise ValueError(f"{field_name} is required.")
    try:
        parsed = Decimal(value)
    except InvalidOperation:
        raise ValueError(f"{field_name} must be a valid number.") from None
    if not parsed.is_finite():
        raise ValueError(f"{field_name} must be a valid number.")
    if abs(parsed) >= _MAX_ABS:
        raise ValueError(f"{field_name} is too large.")
    return parsed.quantize(_CENT)


def parse_decimal(
    raw: str | None,
    field_name: str,
    *,
    max_abs: Decimal = Decimal("100000000"),
    allow_negative: bool = False,
) -> Decimal:
    """Parse a finite, bounded Decimal (shares, prices, property values).

    Like parse_money, but without rounding to cents. Raises ValueError with a
    user-facing message on bad input.
    """
    value = (raw or "").replace(",", "").replace("$", "").strip()
    if not value:
        raise ValueError(f"{field_name} is required.")
    try:
        parsed = Decimal(value)
    except InvalidOperation:
        raise ValueError(f"{field_name} must be a valid number.") from None
    if not parsed.is_finite():
        raise ValueError(f"{field_name} must be a valid number.")
    if not allow_negative and parsed < 0:
        raise ValueError(f"{field_name} cannot be negative.")
    if abs(parsed) >= max_abs:
        raise ValueError(f"{field_name} is too large.")
    return parsed


def finite_positive(value) -> Decimal | None:
    """Coerce an external price (float/str/None) to a usable Decimal, else None.

    yfinance returns float('nan') for missing fields; NaN is truthy, so an
    ``info.get(a) or info.get(b)`` fallback would happily pick it.
    """
    if value is None:
        return None
    try:
        parsed = Decimal(str(value))
    except (InvalidOperation, ValueError):
        return None
    if not parsed.is_finite() or parsed <= 0:
        return None
    return parsed
