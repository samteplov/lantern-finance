"""Length checks for text saved to sized columns (security review, 12-31).

Postgres refuses a value longer than its ``String(n)`` column, and the request
failed with a 500; SQLite (the tests) stores it anyway, so nothing caught it.
The limit is read from the column itself, so it can't drift from the schema.
"""
from enum import Enum


def column_limit(column) -> int | None:
    return getattr(getattr(column, "type", None), "length", None)


def length_problem(value: str | None, column, label: str) -> str | None:
    """The message to show if ``value`` doesn't fit ``column``, else None.

    For routes that answer with the message directly (no exception text in a
    response, which CodeQL flags as possible stack-trace exposure).
    """
    limit = column_limit(column)
    if value is not None and limit is not None and len(value) > limit:
        return f"{label} must be {limit} characters or fewer."
    return None


def check_length(value: str | None, column, label: str) -> str | None:
    """``value`` unchanged if it fits ``column``; ValueError otherwise."""
    problem = length_problem(value, column, label)
    if problem:
        raise ValueError(problem)
    return value


def fit(value: str, column) -> str:
    """``value`` cut to the column's length, for text the app builds itself."""
    limit = column_limit(column)
    return value[:limit] if limit else value


def parse_choice(enum_type: type[Enum], value: str | None, label: str):
    """A member of ``enum_type`` by value; ValueError naming the field otherwise."""
    try:
        return enum_type(value)
    except ValueError:
        raise ValueError(f"Choose a valid {label}.") from None
