import hashlib
import hmac
import secrets
from urllib.parse import quote, urlsplit

# OWASP-recommended minimum for PBKDF2-HMAC-SHA256 as of 2023.
DEFAULT_PBKDF2_ITERATIONS = 600_000


def hash_password(plain_password: str, iterations: int = DEFAULT_PBKDF2_ITERATIONS) -> str:
    """Produce a pbkdf2_sha256$... string accepted by verify_password."""
    salt = secrets.token_hex(16)
    derived = hashlib.pbkdf2_hmac(
        "sha256",
        plain_password.encode("utf-8"),
        salt.encode("utf-8"),
        iterations,
    ).hex()
    return f"pbkdf2_sha256${iterations}${salt}${derived}"


def _equal(a: str, b: str) -> bool:
    # compare_digest raises TypeError for str with non-ASCII characters, which
    # turned a non-ASCII password (or a non-ASCII byte in a hash) into a 500.
    return hmac.compare_digest(a.encode("utf-8"), b.encode("utf-8"))


def verify_password(input_password: str, configured_password: str) -> bool:
    """Verify plain input password against configured value.

    Supported formats for configured_password:
    - plain text
    - sha256:<hex_digest>
    - pbkdf2_sha256$<iterations>$<salt>$<hex_digest>
    """
    if configured_password.startswith("sha256:"):
        expected = configured_password.split(":", 1)[1].strip().lower()
        actual = hashlib.sha256(input_password.encode("utf-8")).hexdigest().lower()
        return _equal(actual, expected)

    if configured_password.startswith("pbkdf2_sha256$"):
        parts = configured_password.split("$")
        if len(parts) != 4:
            return False
        _, iterations_str, salt, expected = parts
        try:
            iterations = int(iterations_str)
        except ValueError:
            return False
        derived = hashlib.pbkdf2_hmac(
            "sha256",
            input_password.encode("utf-8"),
            salt.encode("utf-8"),
            iterations,
        ).hex()
        return _equal(derived.lower(), expected.lower())

    return _equal(input_password, configured_password)


def sanitize_next_path(next_path: str | None) -> str:
    if not next_path:
        return "/"
    # "//host" and "/\\host" are protocol-relative in browsers: another site.
    # Browsers also drop tabs and newlines from URLs ("/\t/host" is "//host")
    # and treat "\\" as "/", so refuse control characters and backslashes.
    if not next_path.startswith("/") or next_path.startswith("//"):
        return "/"
    if "\\" in next_path or any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in next_path):
        return "/"
    parts = urlsplit(next_path)
    if parts.scheme or parts.netloc:
        return "/"
    return next_path


def build_login_redirect_path(next_path: str) -> str:
    return f"/login?next={quote(next_path, safe='')}"


SESSION_FINGERPRINT_KEY = "auth_fp"


def session_fingerprint(settings) -> str:
    """Ties a login session to the credentials it was made with (ROADMAP B-12).

    Stored in the session at login and compared on every request, so changing
    AUTH_USERNAME or AUTH_PASSWORD signs out existing sessions; changing
    SECRET_KEY already did. Keyed with SECRET_KEY, so the cookie never carries
    anything derived from the password alone.
    """
    message = f"{settings.auth_username}\0{settings.auth_password}".encode("utf-8")
    return hmac.new(settings.secret_key.encode("utf-8"), message, hashlib.sha256).hexdigest()[:32]


def session_is_valid(session, settings) -> bool:
    """True when the session is logged in with the current credentials.

    A session from before fingerprints existed is accepted once and bound to
    the current credentials, so deploying this doesn't sign anyone out; a
    later credential change ends it like any other session.
    """
    if not session.get("authenticated"):
        return False
    if SESSION_FINGERPRINT_KEY not in session:
        session[SESSION_FINGERPRINT_KEY] = session_fingerprint(settings)
        return True
    return hmac.compare_digest(
        str(session.get(SESSION_FINGERPRINT_KEY, "")).encode(), session_fingerprint(settings).encode()
    )
