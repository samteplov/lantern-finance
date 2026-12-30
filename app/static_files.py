"""Versioned static URLs and their cache headers (ROADMAP PERF-7).

Static files had no Cache-Control, so browsers guessed. Templates now link
``static_url("js/x.js")``, which appends ``?v=<content hash>``. A versioned URL
can be cached for a year: a deploy that changes the file changes the URL.
Anything requested without ``v`` must be revalidated (a cheap 304 via ETag).
"""
import hashlib
from pathlib import Path
from urllib.parse import parse_qs

from fastapi.staticfiles import StaticFiles

STATIC_DIR = Path(__file__).resolve().parent / "static"
IMMUTABLE = "public, max-age=31536000, immutable"
REVALIDATE = "no-cache"

# path -> (mtime_ns, size, version). Re-hashed when the file changes, so with
# docker-compose.dev.yml's bind mount an edited asset is picked up without a
# restart (uvicorn --reload watches only .py). Production images never change.
_versions: dict[str, tuple[int, int, str]] = {}


def static_url(path: str) -> str:
    """``/static/<path>?v=<first 12 hex of sha256>``; unversioned if the file is missing."""
    path = path.lstrip("/")
    file = STATIC_DIR / path
    try:
        stat = file.stat()
    except OSError:
        return f"/static/{path}"
    cached = _versions.get(path)
    if cached and cached[:2] == (stat.st_mtime_ns, stat.st_size):
        version = cached[2]
    else:
        version = hashlib.sha256(file.read_bytes()).hexdigest()[:12]
        _versions[path] = (stat.st_mtime_ns, stat.st_size, version)
    return f"/static/{path}?v={version}"


class VersionedStaticFiles(StaticFiles):
    async def get_response(self, path, scope):
        response = await super().get_response(path, scope)
        if response.status_code in (200, 304):
            query = parse_qs(scope.get("query_string", b"").decode("latin-1"))
            response.headers["Cache-Control"] = IMMUTABLE if query.get("v") else REVALIDATE
        return response
