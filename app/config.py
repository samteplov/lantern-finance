import logging
import re
from functools import lru_cache

from urllib.parse import urlsplit, urlunsplit

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

logger = logging.getLogger(__name__)

# Every placeholder ever shipped as a default, in .env.example, or in the README.
# tests/test_config.py checks that the examples in those files stay in these sets.
# Compared case-insensitively after stripping whitespace.
PLACEHOLDER_SECRET_KEYS = frozenset({
    "change-this-in-production",  # Settings default
    "change-this-to-a-secure-random-string",  # .env.example
    "replace-with-a-long-random-string",  # README
})
PLACEHOLDER_PASSWORDS = frozenset({
    "admin",  # Settings default
    "change-this-password",  # .env.example
    "replace-with-a-strong-password",  # README
})
# Shorter keys only log a warning: refusing to boot would break existing
# installs whose key is real but short.
RECOMMENDED_SECRET_KEY_LENGTH = 32
# The docs' example ENCRYPTION_KEY: it would boot, then fail when SimpleFIN is saved.
PLACEHOLDER_ENCRYPTION_KEYS = frozenset({"replace-with-a-fernet-key"})
SECRET_KEY_HINT = 'Generate one with: python3 -c "import secrets; print(secrets.token_urlsafe(48))"'


def normalize_database_url(url: str) -> str:
    """Accept the Postgres URLs hosting platforms hand out (postgres://...,
    postgresql://..., ?sslmode=require) as the asyncpg URL the app needs.
    A postgresql+asyncpg:// URL without sslmode, and anything else, is unchanged."""
    for prefix in ("postgres://", "postgresql://"):
        if url.startswith(prefix):
            url = "postgresql+asyncpg://" + url[len(prefix):]
            break
    if not url.startswith("postgresql+asyncpg://"):
        return url
    parts = urlsplit(url)
    # asyncpg takes the same values under the name "ssl". Only the key changes:
    # the rest of the query stays byte for byte.
    query = re.sub(r"(^|&)sslmode=", r"\1ssl=", parts.query)
    return url if query == parts.query else urlunsplit(parts._replace(query=query))


class Settings(BaseSettings):
    database_url: str = "postgresql+asyncpg://user:pass@localhost:5432/finance"
    redis_url: str = "redis://localhost:6379/0"
    secret_key: str = "change-this-in-production"
    encryption_key: str | None = None
    auth_enabled: bool = True
    auth_username: str = "admin"
    auth_password: str = "admin"
    # How long a login lasts. 14 days was the fixed lifetime before it was
    # configurable (B-12); shorten it with SESSION_MAX_AGE_DAYS.
    session_max_age_days: int = Field(14, ge=1, le=365)

    # SimpleFIN settings
    simplefin_access_url: str | None = None

    # Sync settings
    sync_interval_hours: int = 24
    # ENG-4: the daily jobs (sync, then prices, then the net-worth snapshot)
    # run once a day at or after this hour, in the household time zone.
    daily_jobs_hour: int = Field(4, ge=0, le=23)

    # Logging
    log_level: str = "INFO"

    # The host name(s) browsers use, comma-separated (e.g. finance.example.com),
    # for a hosting platform whose proxy doesn't pass the original Host header
    # on. The cross-site request check accepts these as well as Host. Empty
    # (the default) checks against Host only, as before.
    public_hosts: str = ""

    @field_validator("database_url")
    @classmethod
    def _asyncpg_database_url(cls, value: str) -> str:
        return normalize_database_url(value)

    @property
    def public_host_set(self) -> frozenset[str]:
        """Bare host[:port] names; a pasted https://... or trailing / is forgiven."""
        hosts = (re.sub(r"^[a-z]+://", "", h.strip().lower()).strip("/") for h in self.public_hosts.split(","))
        return frozenset(h for h in hosts if h)

    # Pydantic 2 style (ENG-16); behaves exactly like the old nested Config class.
    model_config = SettingsConfigDict(env_file=".env")


@lru_cache
def get_settings() -> Settings:
    return Settings()


def validate_settings(settings: Settings) -> None:
    """Refuse to boot with insecure or missing secrets instead of running unsafe.

    Called explicitly from each process entrypoint (app, worker) rather than
    from get_settings() itself, so tests/scripts that just need a Settings
    instance aren't forced through it.
    """
    secret_key = settings.secret_key.strip()
    if not secret_key or secret_key.lower() in PLACEHOLDER_SECRET_KEYS:
        raise RuntimeError(
            "SECRET_KEY is empty or still set to a documented placeholder. Anyone "
            "who knows the placeholder can forge a logged-in session cookie. "
            f"{SECRET_KEY_HINT} and set it via the SECRET_KEY env var before starting."
        )
    if len(secret_key) < RECOMMENDED_SECRET_KEY_LENGTH:
        logger.warning(
            "SECRET_KEY is only %d characters; %d+ random characters are recommended. "
            "%s. SECRET_KEY only signs the session cookie, so changing it just signs you out.",
            len(secret_key),
            RECOMMENDED_SECRET_KEY_LENGTH,
            SECRET_KEY_HINT,
        )
    if settings.encryption_key and settings.encryption_key.strip().lower() in PLACEHOLDER_ENCRYPTION_KEYS:
        raise RuntimeError(
            "ENCRYPTION_KEY is still the example value. Generate one with "
            '`python3 -c "import base64, os; print(base64.urlsafe_b64encode(os.urandom(32)).decode())"`.'
        )
    if not settings.encryption_key:
        raise RuntimeError(
            "ENCRYPTION_KEY is not set. Generate one with "
            '`python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"` '
            "and set it via the ENCRYPTION_KEY env var before starting."
        )
    if settings.auth_enabled:
        password = settings.auth_password.strip()
        if not password or password.lower() in PLACEHOLDER_PASSWORDS:
            raise RuntimeError(
                "AUTH_ENABLED is true but AUTH_PASSWORD is empty or still set to a "
                "documented placeholder. Set a real password (preferably a "
                "pbkdf2_sha256$ hash from scripts/hash_password.py; plain text and "
                "sha256: are also accepted) via the AUTH_PASSWORD env var before starting."
            )
