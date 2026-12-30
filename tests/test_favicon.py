"""Tab and home-screen icons. v0.2.0 had none: browsers showed a blank tab icon
and every page load's /favicon.ico request was a 404."""
import re
import struct

import pytest
from fastapi.testclient import TestClient

from app.config import get_settings
from app.static_files import STATIC_DIR
from tests.test_page_smoke import smoke_app  # noqa: F401 (fixture)


@pytest.fixture
def web(smoke_app):  # noqa: F811
    get_settings.cache_clear()
    yield TestClient(smoke_app, base_url="https://testserver")
    get_settings.cache_clear()


def test_favicon_ico_is_served_without_login(web):
    response = web.get("/favicon.ico", follow_redirects=False)
    assert response.status_code == 200
    assert response.headers["content-type"] == "image/x-icon"
    assert response.content[:4] == b"\x00\x00\x01\x00"     # an ICO file


def test_login_page_links_icons_that_exist(web):
    page = web.get("/login").text
    links = re.findall(r'<link rel="(icon|apple-touch-icon)"[^>]*href="([^"]+)"', page)
    assert {rel for rel, _ in links} == {"icon", "apple-touch-icon"}
    for _, href in links:
        assert href.startswith("/static/") and "?v=" in href      # versioned, like other assets
        assert web.get(href).status_code == 200, href


def png_info(name):
    """(width, height, colour type) from a PNG's IHDR chunk."""
    data = (STATIC_DIR / name).read_bytes()
    assert data[:8] == b"\x89PNG\r\n\x1a\n" and data[12:16] == b"IHDR"
    width, height = struct.unpack(">II", data[16:24])
    return width, height, data[25]


def test_icon_files_have_the_sizes_the_links_promise():
    assert png_info("favicon-32.png")[:2] == (32, 32)
    # Colour type 2 is RGB, no alpha: iOS fills a transparent icon with black.
    assert png_info("apple-touch-icon.png") == (180, 180, 2)
    ico = (STATIC_DIR / "favicon.ico").read_bytes()
    count = struct.unpack("<H", ico[4:6])[0]
    sizes = {(ico[6 + 16 * i] or 256, ico[7 + 16 * i] or 256) for i in range(count)}
    assert {(16, 16), (32, 32), (48, 48)} <= sizes


def test_every_page_includes_the_icons():
    assert '{% include "partials/favicon.html" %}' in (STATIC_DIR.parent / "templates/base.html").read_text()
