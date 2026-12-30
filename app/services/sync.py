import re
import uuid
from datetime import datetime, date, timedelta
from decimal import Decimal
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.dialects.postgresql import insert

from app.models import Account, AccountType, Category, Transaction, BalanceSnapshot
from app.services.simplefin import SimpleFINClient, SimpleFINAccount, redact_secrets
from app.services.categorizer import Categorizer
from app.services.account_deletion import is_simplefin_id_deleted
from app.timeutils import utcnow


# Descriptions that mean money moved between the user's own accounts. Payment
# apps (Zelle, Venmo, PayPal, Cash App) are no longer listed: they are usually
# real spending or income, and flagging them hid it from every total (C-12).
_TRANSFER_RE = re.compile(r"\b(?:transfer|xfer|wire)\b", re.IGNORECASE)
# Credit card payments (C-12). The checking side used to count as Uncategorized
# spending on top of the card purchases it pays for. Bills paid by autopay
# ("GEICO AUTOPAY") and debit-card purchases ("CARD 1234 NETFLIX AUTOPAY",
# "SQ *CARD PAYMENT") look similar, so the paying side must name a card issuer
# or a credit card, not just say "card". A miss is counted as spending, as
# before; a false match would hide real spending, so these stay narrow.
_PAYMENT_RE = re.compile(
    r"\b(?:payments?|pymts?|pmts?|autopay|auto[\s-]pay|e-?payments?|epay|thank\s+you|crcardpmt)\b",
    re.IGNORECASE,
)
_CARD_ISSUER_RE = re.compile(
    r"\b(?:credit\s*(?:card|crd)|crcardpmt|card\s*member|card\s*(?:services|svcs|serv)|applecard|amex"
    r"|american\s+express"
    r"|(?:discover|visa|mastercard)\s+(?:e-?payments?|epay|autopay|auto[\s-]pay|online|web|mobile))\b",
    re.IGNORECASE,
)
_NOT_CARD_PAYMENT_RE = re.compile(
    r"\b(?:debit|pos|purchase|purch|loan|recurring|on\s+file)\b|\bcard\s*#?\s*(?:x+)?\d{4}\b",
    re.IGNORECASE,
)
# A fee is a charge, never a transfer, even when its description says
# "WIRE TRANSFER FEE", "XFER FEE" or "WIRE TRANS SVC CHARGE".
_FEE_RE = re.compile(
    r"\b(?:fees?"
    r"|(?:service|svc|serv)\.?\s*(?:charges?|chgs?|chrg)"
    r"|(?:wire|transfer|trans|xfer)\s+(?:out\s+|in\s+)?(?:charges?|chgs?))\b",
    re.IGNORECASE,
)
# ...but "NO FEE", "FEE-FREE" and "FEE WAIVED" describe the transfer itself.
_NOT_A_FEE_RE = re.compile(
    r"\bno\s+fees?\b|\bfees?[\s-]*free\b|\bfees?\s+waived\b|\bwaived\s+fees?\b",
    re.IGNORECASE,
)

# Where the most recent successful sync's transfer count is kept (AppSettings),
# for the Settings page: most syncs run in the background.
TRANSFERS_FLAGGED_SETTING = "last_sync_transfers_flagged"

# Money into a card that isn't a payment.
_NOT_CARD_CREDIT_RE = re.compile(
    r"\b(?:refunds?|reversals?|reversed|returns?|returned|dispute|adjustment|rebate|cash\s*back|rewards?|credit\s+voucher)\b",
    re.IGNORECASE,
)
_LEADING_DATE_RE = re.compile(
    r"^(?:\d{1,2}/\d{1,2}(?:/\d{2,4})?|(?:0[1-9]|1[0-2])(?:0[1-9]|[12]\d|3[01]))\s+"
)



def sync_error_summary(stats: dict) -> str:
    """The ``last_sync_error`` text for a finished sync, or "" when it was clean.

    Failed accounts keep their existing message. Institution messages from
    SimpleFIN (B-5) are added after it, or stand alone when every account
    synced: the data that arrived was imported, but the connection needs
    attention, so it must not look like a clean sync.
    """
    parts = []
    failed = stats.get("accounts_failed", 0)
    if failed:
        parts.append(f"{failed} account(s) failed during sync")
    institution = stats.get("institution_errors") or []
    if institution:
        parts.append("SimpleFIN reported: " + "; ".join(institution))
    return "; ".join(parts)

class SyncService:
    def __init__(self, db: AsyncSession, simplefin_client: SimpleFINClient):
        self.db = db
        self.client = simplefin_client
        self.categorizer = Categorizer(db)
        self._flow_category_ids: set[uuid.UUID] | None = None
        # Whether an active credit card account is (or is about to be) synced.
        # Without one, a card payment from checking is the only record of that
        # spending, so it must keep counting (C-12). Set by sync_all.
        self._has_card_account: bool | None = None

    async def sync_all(
        self,
        start_date: datetime | None = None,
    ) -> dict:
        """Sync all accounts and transactions from SimpleFIN."""
        if start_date is None:
            start_date = utcnow() - timedelta(days=90)

        simplefin_accounts = await self.client.fetch_accounts(start_date=start_date)

        stats = {
            "accounts_created": 0,
            "accounts_updated": 0,
            "accounts_failed": 0,
            "transactions_created": 0,
            "transactions_skipped": 0,
            # New transactions this sync marked as transfers, so they can be
            # reviewed: transfers are left out of every total.
            "transfers_flagged": 0,
            "balances_recorded": 0,
            "account_errors": [],
            # Problems SimpleFIN reported without failing the request (B-5).
            "institution_errors": list(getattr(self.client, "last_errors", None) or []),
        }

        self._has_card_account = await self._card_account_synced(simplefin_accounts)

        for sf_account in simplefin_accounts:
            try:
                # Release/flush the savepoint before counting success. A failed
                # account must not roll back earlier accounts in this run.
                async with self.db.begin_nested():
                    account_stats = await self._sync_account(sf_account)
                stats["accounts_created"] += account_stats["account_created"]
                stats["accounts_updated"] += account_stats["account_updated"]
                stats["transactions_created"] += account_stats["transactions_created"]
                stats["transactions_skipped"] += account_stats["transactions_skipped"]
                stats["transfers_flagged"] += account_stats["transfers_flagged"]
                stats["balances_recorded"] += account_stats["balance_recorded"]
            except Exception as exc:
                # last_sync_error is VARCHAR(500); a long database exception
                # must not make recording the error abort the outer transaction.
                error = redact_secrets(str(exc).strip() or exc.__class__.__name__)[:500]
                stats["accounts_failed"] += 1
                stats["account_errors"].append({
                    "account_name": sf_account.name,
                    "error": error,
                })
                # A rollback can expire ORM objects loaded by the categorizer.
                # Reload rules rather than reusing potentially expired objects.
                self.categorizer.invalidate_cache()
                await self._mark_account_sync_error(sf_account.id, error)

        await self.db.commit()
        return stats

    async def _sync_account(self, sf_account: SimpleFINAccount) -> dict:
        """Sync a single account."""
        stats = {
            "account_created": 0,
            "account_updated": 0,
            "transactions_created": 0,
            "transactions_skipped": 0,
            "transfers_flagged": 0,
            "balance_recorded": 0,
        }

        # Find or create account
        result = await self.db.execute(
            select(Account).where(Account.simplefin_id == sf_account.id)
        )
        account = result.scalar_one_or_none()

        # Accounts switched to manual mode are intentionally detached from
        # SimpleFIN sync (e.g. a broken institution connection) - leave their
        # name/balance/transactions alone even if they still show up in the feed.
        if account is not None and account.is_manual:
            return stats

        # The user permanently deleted this account. Recreating it would
        # re-import its recent transactions without any of their edits.
        if account is None and await is_simplefin_id_deleted(self.db, sf_account.id):
            return stats

        account_type_str = SimpleFINClient.infer_account_type(sf_account)
        account_type = AccountType(account_type_str)
        is_asset = not SimpleFINClient.is_liability(account_type_str)

        if account is None:
            account = Account(
                simplefin_id=sf_account.id,
                name=sf_account.name,
                institution=sf_account.org_name,
                account_type=account_type,
                is_asset=is_asset,
                is_active=True,
            )
            self.db.add(account)
            await self.db.flush()
            stats["account_created"] = 1
        else:
            # The bank's name is only the starting name. After that, name and
            # is_active belong to the user (the account edit form, the
            # enable/disable toggle, and merge), and sync never changes them:
            # resetting the name undid renames, and reactivating put disabled
            # accounts back into every total. Nothing in sync deactivates an
            # account, so there is no "sync turned it off" case to undo.
            # A disabled account still imports transactions and balances, so its
            # history is complete if the user re-enables it.
            account.institution = sf_account.org_name
            account.updated_at = utcnow()
            stats["account_updated"] = 1

        # Sync transactions
        for sf_txn in sf_account.transactions:
            created, is_transfer = await self._sync_transaction(account, sf_txn)
            if created:
                stats["transactions_created"] += 1
                if is_transfer:
                    stats["transfers_flagged"] += 1
            else:
                stats["transactions_skipped"] += 1

        # Record balance snapshot
        await self._record_balance(account.id, sf_account.balance, sf_account.balance_date)
        stats["balance_recorded"] = 1
        account.last_synced_at = utcnow()
        account.last_balance_date = sf_account.balance_date.date()
        account.last_sync_error = None

        return stats

    async def _mark_account_sync_error(self, simplefin_id: str, error: str) -> None:
        result = await self.db.execute(
            select(Account).where(Account.simplefin_id == simplefin_id)
        )
        account = result.scalar_one_or_none()
        if account:
            account.last_sync_error = error

    async def _investment_flow_category_ids(self) -> set[uuid.UUID]:
        """Categories with an Investment Flow Type, loaded once per sync run."""
        if self._flow_category_ids is None:
            result = await self.db.execute(
                select(Category.id).where(Category.investment_flow_type != Category.INVESTMENT_FLOW_NONE)
            )
            self._flow_category_ids = set(result.scalars().all())
        return self._flow_category_ids

    async def _sync_transaction(
        self,
        account: Account,
        sf_txn,
    ) -> tuple[bool, bool]:
        """Sync a single transaction. Returns (created, is_transfer).

        The transfer flag is decided only here, when the row is first inserted.
        A row that already exists is skipped (ON CONFLICT DO NOTHING), so later
        syncs never change a flag, including one the user set by hand.
        """
        # Auto-categorize
        category_id = await self.categorizer.categorize(sf_txn.description)

        # Clean description
        clean_desc = self._clean_description(sf_txn.description)

        if self._has_card_account is None:
            self._has_card_account = await self._card_account_synced([])
        is_transfer = self.decide_is_transfer(
            sf_txn.description,
            sf_txn.amount,
            account.account_type,
            category_has_investment_flow=category_id in await self._investment_flow_category_ids(),
            card_account_synced=self._has_card_account,
        )

        stmt = insert(Transaction).values(
            account_id=account.id,
            simplefin_id=sf_txn.id,
            date=sf_txn.posted.date(),
            amount=sf_txn.amount,
            description=sf_txn.description,
            clean_description=clean_desc,
            category_id=category_id,
            auto_categorized=category_id is not None,
            is_transfer=is_transfer,
        ).on_conflict_do_nothing(
            index_elements=["account_id", "simplefin_id"]
        ).returning(Transaction.id)

        result = await self.db.execute(stmt)
        return result.scalar_one_or_none() is not None, is_transfer

    async def _record_balance(
        self,
        account_id: uuid.UUID,
        balance: Decimal,
        balance_date: datetime,
    ) -> None:
        """Record a balance snapshot."""
        snapshot_date = balance_date.date()

        stmt = insert(BalanceSnapshot).values(
            account_id=account_id,
            date=snapshot_date,
            balance=balance,
        )
        stmt = stmt.on_conflict_do_update(
            constraint="uq_account_date",
            set_={"balance": balance},
        )
        await self.db.execute(stmt)

        # Any snapshot dated after the bank's balance-date can only be a daily
        # carry-forward copy (snapshot_daily_account_balances). When the bank's
        # balance-date lags, those copies are newer than the real balance and
        # every "latest balance" query would read the stale copy forever.
        await self.db.execute(
            update(BalanceSnapshot)
            .where(
                BalanceSnapshot.account_id == account_id,
                BalanceSnapshot.date > snapshot_date,
            )
            .values(balance=balance)
        )

    @staticmethod
    def _clean_description(description: str) -> str:
        """Clean up transaction description."""
        desc = description.upper().strip()

        # Remove common prefixes
        prefixes = [
            "PURCHASE AUTHORIZED ON",
            "RECURRING PAYMENT AUTHORIZED ON",
            "PAYMENT TO",
            "PAYMENT FROM",
            "DIRECT DEBIT",
            "ACH PAYMENT",
            "DEBIT CARD PURCHASE",
            "POS PURCHASE",
            "CHECKCARD",
            "SQ *",
            "TST* ",
        ]
        for prefix in prefixes:
            if desc.startswith(prefix):
                desc = desc[len(prefix):].strip()

        # Remove a leading transaction date left behind by the prefix
        # ("PURCHASE AUTHORIZED ON 01/15 ...", "CHECKCARD 0115 ...").
        desc = _LEADING_DATE_RE.sub("", desc)

        # Remove trailing reference numbers. Alphanumeric references must
        # contain a digit so real words ("STARBUCKS", "SUPERCENTER") survive.
        desc = re.sub(r"\s+\d{4,}$", "", desc)
        desc = re.sub(r"\s+(?=[A-Z0-9]*\d)[A-Z0-9]{8,}$", "", desc)
        desc = re.sub(r"\s+#\d+$", "", desc)

        # Remove date patterns
        desc = re.sub(r"\s+\d{2}/\d{2}\s*$", "", desc)

        # Truncate and title case
        desc = desc[:50].strip()
        return desc.title() if desc else description[:50]

    @staticmethod
    def _is_transfer(description: str) -> bool:
        """Detect if transaction is likely a transfer.

        Matches whole words only: a plain substring check flagged bills such
        as "VERIZON WIRELESS" ("wire") as transfers, silently excluding them
        from spending totals.
        """
        return _TRANSFER_RE.search(description) is not None

    @staticmethod
    def _account_type_value(account_type) -> str:
        return getattr(account_type, "value", account_type)

    @staticmethod
    def _is_fee(description: str) -> bool:
        return bool(_FEE_RE.search(_NOT_A_FEE_RE.sub(" ", description)))

    @classmethod
    def _is_card_payment(cls, description: str, amount, account_type) -> bool:
        """Detect a credit card payment on either side (C-12).

        On the card: money in, described as a payment ("PAYMENT THANK YOU"),
        and not a refund or reversal. On any other account: money out,
        described as a payment to a named card issuer or credit card ("CHASE
        CREDIT CRD AUTOPAY", "AMEX EPAYMENT"), and not a debit-card purchase or
        a loan payment. Misses are counted as spending, as before.
        """
        if not _PAYMENT_RE.search(description):
            return False
        if cls._account_type_value(account_type) == AccountType.CREDIT_CARD.value:
            return amount > 0 and not _NOT_CARD_CREDIT_RE.search(description)
        return (amount < 0 and bool(_CARD_ISSUER_RE.search(description))
                and not _NOT_CARD_PAYMENT_RE.search(description))

    @classmethod
    def decide_is_transfer(cls, description: str, amount, account_type, *,
                           category_has_investment_flow: bool, card_account_synced: bool) -> bool:
        """The transfer flag for a newly imported row (C-12).

        - A "transfer" that is really a fee ("WIRE TRANSFER FEE", "XFER FEE",
          "WIRE TRANS SVC CHARGE") isn't flagged: it's a real charge. Card
          payments skip this check: "CREDIT CRD AUTOPAY NO FEE" is a payment.
        - "transfer", "xfer" or "wire" in the description: a transfer, except
          on a savings or investment account when a rule put the row in a
          contribution, match or withdrawal category. That side is the one to
          count ("ONLINE TRANSFER FROM CHK" on a HYSA); the checking side stays
          flagged, so a rule matching both sides doesn't count the move twice.
        - A credit card payment: a transfer on the card; on the paying account
          only when a card account is synced, since otherwise the payment is
          the only record of that spending.
        """
        type_value = cls._account_type_value(account_type)
        if cls._is_transfer(description):
            if cls._is_fee(description):
                return False
            counted_side = type_value in (AccountType.SAVINGS.value, AccountType.INVESTMENT.value)
            return not (counted_side and category_has_investment_flow)
        if cls._is_card_payment(description, amount, account_type):
            return type_value == AccountType.CREDIT_CARD.value or card_account_synced
        return False

    async def _card_account_synced(self, simplefin_accounts) -> bool:
        """Is an active credit card account already here, or new in this run?"""
        result = await self.db.execute(
            select(Account.simplefin_id, Account.is_active, Account.account_type)
        )
        known = {sf_id: (active, kind) for sf_id, active, kind in result.all()}
        if any(active and self._account_type_value(kind) == AccountType.CREDIT_CARD.value
               for active, kind in known.values()):
            return True
        # New accounts are created active; a deleted one is never recreated.
        for sf_account in simplefin_accounts:
            if (sf_account.id not in known
                    and SimpleFINClient.infer_account_type(sf_account) == AccountType.CREDIT_CARD.value
                    and not await is_simplefin_id_deleted(self.db, sf_account.id)):
                return True
        return False
