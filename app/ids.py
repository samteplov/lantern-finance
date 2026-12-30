"""Parse IDs that arrive in URLs and forms."""
import uuid

from fastapi import HTTPException


def parse_uuid(value: str, *, status_code: int = 404, detail: str = "Not found") -> uuid.UUID:
    """Return ``value`` as a UUID, or raise an HTTP error instead of a 500.

    A malformed ID in a path means the resource doesn't exist, so the default is
    404. Pass ``status_code=400`` for an ID submitted in a form or query string.
    """
    try:
        return uuid.UUID(str(value).strip())
    except (ValueError, AttributeError, TypeError):
        raise HTTPException(status_code=status_code, detail=detail) from None
