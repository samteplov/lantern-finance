import base64
import binascii
import re
import httpx
from dataclasses import dataclass
from datetime import datetime
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from urllib.parse import urlsplit, urlunsplit
from cryptography.fernet import Fernet
from app.timing import timed
from app.config import get_settings
from app.timeutils import local_from_timestamp, local_now


# Both hosts are used by SimpleFIN's official Bridge service:
# https://beta-bridge.simplefin.org/info/developers
SIMPLEFIN_HOSTS = frozenset({"bridge.simplefin.org", "beta-bridge.simplefin.org"})


def validate_simplefin_url(url: str, *, access: bool = False) -> str:
    """Allow only trusted Bridge origins, using the HTTP client's own parser.

    Do not accept arbitrary servers from a token or saved credentials. An exact
    host allowlist (no suffix/wildcard matches) prevents attacker-controlled DNS
    names, internal addresses, and URL parser tricks from reaching the network.
    Never include the supplied URL in validation errors: it can contain secrets.
    """
    if (not url or len(url) > 4096 or "\\" in url
            or any(ch.isspace() or ord(ch) < 32 or ord(ch) == 127 for ch in url)):
        raise ValueError("Invalid SimpleFIN URL.")
    try:
        parsed = httpx.URL(url)
    except (httpx.InvalidURL, ValueError):
        raise ValueError("Invalid SimpleFIN URL.") from None
    if (parsed.scheme != "https" or parsed.host not in SIMPLEFIN_HOSTS
            or parsed.port not in (None, 443)):
        raise ValueError(
            "SimpleFIN requires HTTPS on port 443 at bridge.simplefin.org "
            "or beta-bridge.simplefin.org."
        )
    if parsed.fragment or parsed.query:
        raise ValueError("SimpleFIN URLs must not contain a query or fragment.")
    if access:
        if not parsed.username or not parsed.password:
            raise ValueError("SimpleFIN access URL must include credentials.")
    elif parsed.userinfo:
        raise ValueError("SimpleFIN claim URL must not include credentials.")
    return str(parsed)


def redact_secrets(message: str) -> str:
    """Strip embedded scheme://user:pass@host credentials out of a message.

    Exception text (e.g. from httpx) can end up containing the raw SimpleFIN
    access URL. Apply this before an error message is stored (last_sync_error)
    or rendered in the UI, so a credentialed URL never lands in the DB or on
    screen even if it slips past _split_auth somewhere.
    """
    return re.sub(r"://[^/@\s]+@", "://", message)


@dataclass
class SimpleFINTransaction:
    id: str
    posted: datetime
    amount: Decimal
    description: str
    pending: bool = False


@dataclass
class SimpleFINAccount:
    id: str
    name: str
    org_name: str
    balance: Decimal
    available_balance: Decimal | None
    balance_date: datetime
    currency: str
    transactions: list[SimpleFINTransaction]



# Bounds for values taken from a SimpleFIN response. A NaN or Infinity amount
# (JSON allows both, and Decimal(float("nan")) is NaN) would be stored by
# Postgres and then break every page that adds amounts up; a value too large
# for its column, or a name longer than it, failed that account on every sync.
MAX_TRANSACTION_AMOUNT = Decimal("1e10")   # transactions.amount is Numeric(12, 2)
MAX_BALANCE = Decimal("1e12")              # balance snapshots are Numeric(14, 2)
MAX_NAME_LENGTH = 255                      # accounts.name / institution
MAX_DESCRIPTION_LENGTH = 500               # transactions.description
MAX_ID_LENGTH = 255                        # simplefin_id columns
MAX_FUTURE_YEARS = 5
CENT = Decimal("0.01")


def _sf_amount(raw, limit: Decimal, field: str) -> Decimal:
    """A finite amount within ``limit``, rounded to cents; ValueError otherwise."""
    if raw is None or isinstance(raw, bool):
        raise ValueError(f"{field} is missing")
    try:
        value = Decimal(str(raw).strip())
    except (InvalidOperation, ValueError):
        raise ValueError(f"{field} is not a number") from None
    if not value.is_finite() or abs(value) >= limit:
        raise ValueError(f"{field} is out of range")
    # Half away from zero, as Postgres rounds Numeric(…, 2) (what stored these before).
    return value.quantize(CENT, rounding=ROUND_HALF_UP)


def _sf_time(raw, field: str) -> datetime:
    """A local datetime from an epoch after 1970 and not years in the future."""
    if raw is None or isinstance(raw, bool):
        raise ValueError(f"{field} is missing")
    try:
        seconds = int(Decimal(str(raw).strip()))
        if seconds <= 0:
            raise ValueError
        moment = local_from_timestamp(seconds)
    except (InvalidOperation, ValueError, OverflowError, OSError):
        raise ValueError(f"{field} is not a valid date") from None
    if moment.year > local_now().year + MAX_FUTURE_YEARS:
        raise ValueError(f"{field} is not a valid date")
    return moment


def _sf_id(raw, field: str) -> str:
    text = "" if raw is None else str(raw).strip()
    if not text or len(text) > MAX_ID_LENGTH:
        raise ValueError(f"{field} is missing or too long")
    return text


def _sf_text(raw, default: str, limit: int) -> str:
    """A name: whitespace runs collapsed, cut to ``limit``."""
    text = " ".join(str(raw).split()) if raw is not None else ""
    return (text or default)[:limit]


def _sf_description(raw) -> str:
    """A transaction description as the bank sent it, inner spacing kept (rules,
    search and older rows all use the raw text): only the ends are stripped, NUL
    removed (Postgres refuses it) and the length cut to the column."""
    text = str(raw).replace("\x00", "").strip() if raw is not None else ""
    return text[:MAX_DESCRIPTION_LENGTH]


def _sf_optional(parse, raw, fallback):
    """An optional field: a bad value falls back like a missing one would,
    rather than skipping the account and its transactions."""
    if raw in (None, ""):
        return fallback()
    try:
        return parse(raw)
    except (ValueError, TypeError):
        return fallback()


def _positive_number(raw) -> bool:
    try:
        return not isinstance(raw, bool) and float(raw) > 0
    except (TypeError, ValueError):
        return False


MAX_PROTOCOL_ERRORS = 10
MAX_PROTOCOL_ERROR_LENGTH = 300


def parse_protocol_errors(data) -> list[str]:
    """Messages from a SimpleFIN /accounts response, redacted and bounded.

    The protocol reports problems that don't fail the request, such as an
    institution that needs re-authentication, as a top-level ``errors`` list of
    strings; newer bridges also send ``errlist`` objects with a ``msg``. They
    were ignored, so a broken connection looked like a clean sync (ROADMAP B-5).
    """
    if not isinstance(data, dict):
        return []
    raw: list = []
    for key in ("errors", "errlist"):
        value = data.get(key)
        if isinstance(value, list):
            raw.extend(value)
    messages: list[str] = []
    for item in raw:
        if isinstance(item, dict):
            item = item.get("msg") or item.get("message") or item.get("code") or ""
        text = " ".join(str(item).split())
        if not text:
            continue
        text = redact_secrets(text)[:MAX_PROTOCOL_ERROR_LENGTH]
        if text not in messages:
            messages.append(text)
        if len(messages) == MAX_PROTOCOL_ERRORS:
            break
    return messages

class SimpleFINClient:
    def __init__(self, access_url: str | None = None):
        self.access_url = access_url
        # Messages SimpleFIN returned with the last fetch_accounts() call, e.g. an
        # institution that needs you to sign in again (ROADMAP B-5).
        self.last_errors: list[str] = []

    @staticmethod
    def get_encryption_key() -> bytes:
        settings = get_settings()
        return settings.encryption_key.encode()

    @classmethod
    def encrypt_credentials(cls, access_url: str) -> str:
        fernet = Fernet(cls.get_encryption_key())
        return fernet.encrypt(access_url.encode()).decode()

    @classmethod
    def decrypt_credentials(cls, encrypted: str) -> str:
        fernet = Fernet(cls.get_encryption_key())
        return fernet.decrypt(encrypted.encode()).decode()

    @staticmethod
    def _split_auth(url: str) -> tuple[str, httpx.BasicAuth | None]:
        """Split embedded Basic Auth credentials out of a URL.

        SimpleFIN access URLs embed credentials as https://user:pass@host/...
        Passing that whole URL straight to httpx means the credentials show
        up anywhere the request URL gets logged or stringified (httpx's own
        request logger, raise_for_status() error messages, etc). Stripping
        them out and passing an httpx.BasicAuth instead keeps the URL itself
        credential-free everywhere downstream.
        """
        parts = urlsplit(url)
        if parts.username is None:
            return url, None
        netloc = parts.hostname or ""
        if parts.port:
            netloc += f":{parts.port}"
        clean_url = urlunsplit((parts.scheme, netloc, parts.path, parts.query, parts.fragment))
        return clean_url, httpx.BasicAuth(parts.username, parts.password or "")

    @staticmethod
    async def claim_access_url(setup_token: str) -> str:
        """Exchange a setup token for a permanent access URL."""
        try:
            claim_url = base64.b64decode(setup_token.strip(), validate=True).decode("utf-8")
        except (binascii.Error, UnicodeError, ValueError):
            raise ValueError("Invalid SimpleFIN setup token.") from None
        claim_url = validate_simplefin_url(claim_url)

        async with httpx.AsyncClient(follow_redirects=False, trust_env=False) as client:
            response = await client.post(claim_url)
            response.raise_for_status()
            return validate_simplefin_url(response.text.strip(), access=True)

    async def fetch_accounts(
        self,
        start_date: datetime | None = None,
        end_date: datetime | None = None,
    ) -> list[SimpleFINAccount]:
        """Fetch accounts and transactions from SimpleFIN."""
        if not self.access_url:
            raise ValueError("Access URL not configured")

        # Build URL with optional date range, keeping credentials out of the
        # URL itself (see _split_auth) so they can't leak via request logging
        # or error messages.
        validated_url = validate_simplefin_url(self.access_url, access=True)
        base_url, auth = self._split_auth(validated_url)
        url = f"{base_url.rstrip('/')}/accounts"
        params = {}
        if start_date:
            params["start-date"] = str(int(start_date.timestamp()))
        if end_date:
            params["end-date"] = str(int(end_date.timestamp()))

        async with httpx.AsyncClient(auth=auth, follow_redirects=False, trust_env=False) as client:
            with timed("simplefin.accounts"):  # never the URL: it holds the credential
                response = await client.get(url, params=params, timeout=60.0)
            response.raise_for_status()
            data = response.json()

        self.last_errors = parse_protocol_errors(data)

        accounts = []
        skipped: list[str] = []
        raw_accounts = data.get("accounts") if isinstance(data, dict) else None
        for index, acc_data in enumerate(raw_accounts if isinstance(raw_accounts, list) else []):
            # Each account, and each transaction in it, is parsed on its own:
            # one malformed row used to raise out of here and fail the whole
            # sync, every account included, on every sync until it aged out.
            try:
                account = self._parse_account(acc_data, skipped)
            except (ValueError, TypeError, AttributeError) as exc:
                skipped.append(f"Skipped account #{index + 1} in the SimpleFIN response: {exc}")
                continue
            accounts.append(account)

        for message in skipped[:MAX_PROTOCOL_ERRORS]:
            message = redact_secrets(message)[:MAX_PROTOCOL_ERROR_LENGTH]
            if message not in self.last_errors:
                self.last_errors.append(message)
        if len(skipped) > MAX_PROTOCOL_ERRORS:
            self.last_errors.append(f"…and {len(skipped) - MAX_PROTOCOL_ERRORS} more rows skipped.")
        return accounts

    @staticmethod
    def _parse_account(acc_data, skipped: list[str]) -> SimpleFINAccount:
        if not isinstance(acc_data, dict):
            raise ValueError("not an object")
        account_id = _sf_id(acc_data.get("id"), "id")
        name = _sf_text(acc_data.get("name"), "Unknown", MAX_NAME_LENGTH)
        org = acc_data.get("org")
        org_name = _sf_text(org.get("name") if isinstance(org, dict) else None, "Unknown", MAX_NAME_LENGTH)

        transactions = []
        seen: set[str] = set()
        raw_transactions = acc_data.get("transactions")
        for txn_data in raw_transactions if isinstance(raw_transactions, list) else []:
            label = "a transaction"
            try:
                if not isinstance(txn_data, dict):
                    raise ValueError("not an object")
                if txn_data.get("pending") and not _positive_number(txn_data.get("posted")):
                    # A pending row with no posted date yet: it arrives again once
                    # it posts. Not an error, so not reported on every sync.
                    continue
                txn_id = _sf_id(txn_data.get("id"), "id")
                label = f"transaction {txn_id[:40]}"
                transaction = SimpleFINTransaction(
                    id=txn_id,
                    posted=_sf_time(txn_data.get("posted"), "posted date"),
                    amount=_sf_amount(txn_data.get("amount"), MAX_TRANSACTION_AMOUNT, "amount"),
                    description=_sf_description(txn_data.get("description")),
                    pending=bool(txn_data.get("pending", False)),
                )
            except (ValueError, TypeError) as exc:
                skipped.append(f"Skipped {label} in {name}: {exc}")
                continue
            if txn_id in seen:   # the same id twice in one response: keep the first
                continue
            seen.add(txn_id)
            transactions.append(transaction)

        available = acc_data.get("available-balance")
        balance_date = acc_data.get("balance-date")
        return SimpleFINAccount(
            id=account_id,
            name=name,
            org_name=org_name,
            balance=_sf_amount(acc_data.get("balance", "0"), MAX_BALANCE, "balance"),
            available_balance=_sf_optional(
                lambda raw: _sf_amount(raw, MAX_BALANCE, "available balance"), available, lambda: None),
            balance_date=_sf_optional(
                lambda raw: _sf_time(raw, "balance date"), balance_date, local_now),
            currency=_sf_text(acc_data.get("currency"), "USD", 16),
            transactions=transactions,
        )

    # Whole-word patterns, tried in this order (ROADMAP B-20). Substring checks
    # made "SavorOne" (a credit card) a savings account because "sav" matched
    # first, and "Tiara" an IRA. Card keywords now come before savings, and
    # "credit union" is not a card.
    _TYPE_PATTERNS = [
        ("credit_card", re.compile(r"\b(?:credit|card|visa|mastercard|amex)\b")),
        ("checking", re.compile(r"\b(?:checking|chk)\b")),
        ("savings", re.compile(r"\b(?:savings?|sav|money market)\b")),
        ("loan", re.compile(r"\b(?:loans?|mortgage|auto)\b")),
    ]
    _INVESTMENT_PATTERN = re.compile(
        r"(?<![a-z0-9])(?:401\(?k\)?|ira|roth|brokerage|investments?|fidelity|vanguard|schwab)(?![a-z0-9])"
    )

    @staticmethod
    def infer_account_type(account: SimpleFINAccount) -> str:
        """Infer the type of a newly imported account from its name and institution.

        Used only when sync creates an account; the user can change it afterwards.
        """
        name = re.sub(r"\bcredit union\b", " ", account.name.lower())
        org = account.org_name.lower()
        for account_type, pattern in SimpleFINClient._TYPE_PATTERNS[:3]:
            if pattern.search(name):
                return account_type
        if SimpleFINClient._INVESTMENT_PATTERN.search(name) or SimpleFINClient._INVESTMENT_PATTERN.search(org):
            return "investment"
        if SimpleFINClient._TYPE_PATTERNS[3][1].search(name):
            return "loan"
        return "other"

    @staticmethod
    def is_liability(account_type: str) -> bool:
        """Determine if account type is a liability."""
        return account_type in ["credit_card", "loan"]
