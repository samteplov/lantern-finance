import asyncio
import hmac
from fastapi import APIRouter, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from app.template_utils import Jinja2Templates

from app.auth import (
    SESSION_FINGERPRINT_KEY,
    sanitize_next_path,
    session_fingerprint,
    session_is_valid,
    verify_password,
)
from app.config import get_settings
from app.rate_limit import limiter

router = APIRouter()
templates = Jinja2Templates(directory="app/templates")


@router.get("/login", response_class=HTMLResponse)
async def login_page(request: Request, next: str | None = None):
    if session_is_valid(request.session, get_settings()):
        return RedirectResponse(url=sanitize_next_path(next), status_code=303)

    return templates.TemplateResponse(
        "auth/login.html",
        {
            "request": request,
            "error": None,
            "next": sanitize_next_path(next),
        },
    )


@router.post("/login", response_class=HTMLResponse)
@limiter.limit("5/minute")
async def login(
    request: Request,
    username: str = Form(...),
    password: str = Form(...),
    next: str = Form("/"),
):
    settings = get_settings()
    next_path = sanitize_next_path(next)

    # PBKDF2 takes ~0.1-1 s by design. In a worker thread (hashlib releases the
    # GIL) it no longer stalls every other request during a login (B-10).
    # Always checked, even for a wrong username: skipping it made a wrong
    # username answer at once and the right one slowly, revealing it.
    password_ok = await asyncio.to_thread(verify_password, password, settings.auth_password)
    username_ok = hmac.compare_digest(username.encode("utf-8"), settings.auth_username.encode("utf-8"))
    if username_ok and password_ok:
        request.session.clear()  # start a fresh session at login
        request.session["authenticated"] = True
        request.session[SESSION_FINGERPRINT_KEY] = session_fingerprint(settings)
        return RedirectResponse(url=next_path, status_code=303)

    return templates.TemplateResponse(
        "auth/login.html",
        {
            "request": request,
            "error": "Invalid username or password",
            "next": next_path,
        },
        status_code=401,
    )


@router.post("/logout")
async def logout(request: Request):
    request.session.clear()
    return RedirectResponse(url="/login", status_code=303)
