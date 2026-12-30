"""Safe, permanent deletion of unused accounts.

The preview page and the delete action share ``assess_account_deletion`` so the
user always sees exactly the checks the server enforces. ``delete_account``
re-runs every check inside the same database transaction as the delete.
"""

import logging
import unicodedata
import uuid
from dataclasses import dataclass, field
from datetime import date

from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import (
    Account,
    BalanceSnapshot,
    DeletedSimpleFINAccount,
    Holding,
    Property,
    PropertyReceipt,
    PropertyTransaction,
    RecurringCashFlow,
    Transaction,
)
from app.timeutils import utcnow

logger = logging.getLogger(__name__)


class AccountDeletionError(Exception):
    """Deletion was refused; nothing was changed."""

    def __init__(self, message: str, status_code: int = 409):
        super().__init__(message)
        self.status_code = status_code


@dataclass
class AccountDeletionImpact:
    account_id: uuid.UUID
    account_name: str
    transaction_count: int = 0
    first_transaction_date: date | None = None
    last_transaction_date: date | None = None
    manually_categorized_count: int = 0
    hidden_count: int = 0
    balance_snapshot_count: int = 0
    holding_count: int = 0
    recurring_cash_flow_count: int = 0
    rental_link_count: int = 0
    receipt_count: int = 0
    loan_for_properties: list[str] = field(default_factory=list)
    simplefin_id: str | None = None
    blockers: list[str] = field(default_factory=list)

    @property
    def can_delete(self) -> bool:
        return not self.blockers

    @property
    def creates_tombstone(self) -> bool:
        return self.simplefin_id is not None


async def assess_account_deletion(db: AsyncSession, account: Account) -> AccountDeletionImpact:
    """Count everything deleting ``account`` would remove and list any blockers."""
    impact = AccountDeletionImpact(
        account_id=account.id,
        account_name=account.name,
        simplefin_id=account.simplefin_id,
    )

    txn_stats = (
        await db.execute(
            select(
                func.count(Transaction.id),
                func.min(Transaction.date),
                func.max(Transaction.date),
            ).where(Transaction.account_id == account.id)
        )
    ).one()
    impact.transaction_count = txn_stats[0] or 0
    impact.first_transaction_date = txn_stats[1]
    impact.last_transaction_date = txn_stats[2]

    impact.manually_categorized_count = await _count(
        db,
        select(func.count(Transaction.id)).where(
            Transaction.account_id == account.id,
            Transaction.category_id.is_not(None),
            Transaction.auto_categorized.is_(False),
        ),
    )
    impact.hidden_count = await _count(
        db,
        select(func.count(Transaction.id)).where(
            Transaction.account_id == account.id,
            Transaction.is_hidden.is_(True),
        ),
    )
    impact.balance_snapshot_count = await _count(
        db,
        select(func.count(BalanceSnapshot.id)).where(BalanceSnapshot.account_id == account.id),
    )
    impact.holding_count = await _count(
        db, select(func.count(Holding.id)).where(Holding.account_id == account.id)
    )
    impact.recurring_cash_flow_count = await _count(
        db,
        select(func.count(RecurringCashFlow.id)).where(
            RecurringCashFlow.account_id == account.id
        ),
    )
    account_txn_ids = select(Transaction.id).where(Transaction.account_id == account.id)
    impact.rental_link_count = await _count(
        db,
        select(func.count(PropertyTransaction.transaction_id)).where(
            PropertyTransaction.transaction_id.in_(account_txn_ids)
        ),
    )
    impact.receipt_count = await _count(
        db,
        select(func.count(PropertyReceipt.id)).where(
            PropertyReceipt.transaction_id.in_(account_txn_ids)
        ),
    )
    impact.loan_for_properties = list(
        (
            await db.scalars(
                select(Property.name)
                .where(Property.loan_account_id == account.id)
                .order_by(Property.name)
            )
        ).all()
    )

    if account.is_active:
        impact.blockers.append(
            "The account is still enabled. Disable it first so you can confirm "
            "nothing on the dashboard or reports changes before deleting it."
        )
    if account.simplefin_id and not account.is_manual:
        impact.blockers.append(
            "The account is still synced from SimpleFIN. Switch it to manual first; "
            "otherwise the next sync would turn it back on."
        )
    if impact.loan_for_properties:
        impact.blockers.append(
            "It is the loan account for: "
            + ", ".join(impact.loan_for_properties)
            + ". Remove the loan link on the property first."
        )
    if impact.rental_link_count:
        impact.blockers.append(
            f"{impact.rental_link_count} of its transactions are linked to rental "
            f"properties ({impact.receipt_count} receipt(s) attached). Deleting would "
            "remove them from rental reports. Merge this account into the replacement "
            "account instead, or unlink those transactions first."
        )
    return impact


async def delete_account(
    db: AsyncSession, account_id: uuid.UUID, confirm_name: str
) -> AccountDeletionImpact:
    """Permanently delete an account and its data, or raise and change nothing.

    Commits on success. On any refusal or error the transaction is rolled back.
    """
    try:
        account = await db.scalar(
            select(Account).where(Account.id == account_id).with_for_update()
        )
        if account is None:
            raise AccountDeletionError("Account not found.", status_code=404)

        impact = await assess_account_deletion(db, account)
        if not impact.can_delete:
            raise AccountDeletionError(
                "This account can't be deleted yet. Nothing was changed."
            )
        if normalize_confirmation_name(confirm_name) != normalize_confirmation_name(account.name):
            raise AccountDeletionError(
                "The name you typed doesn't match the account name. Nothing was changed.",
                status_code=400,
            )

        if account.simplefin_id:
            existing = await db.scalar(
                select(DeletedSimpleFINAccount.id).where(
                    DeletedSimpleFINAccount.simplefin_id == account.simplefin_id
                )
            )
            if existing is None:
                db.add(
                    DeletedSimpleFINAccount(
                        simplefin_id=account.simplefin_id,
                        account_name=account.name,
                        institution=account.institution,
                        deleted_at=utcnow(),
                    )
                )

        # Delete children explicitly (several FKs have no ON DELETE CASCADE).
        # Bulk statements avoid loading every row through ORM relationships.
        for model in (Holding, BalanceSnapshot, RecurringCashFlow, Transaction):
            await db.execute(
                delete(model)
                .where(model.account_id == account.id)
                .execution_options(synchronize_session=False)
            )
        await db.execute(
            delete(Account)
            .where(Account.id == account.id)
            .execution_options(synchronize_session=False)
        )
        db.expunge(account)
        await db.commit()
    except Exception:
        await db.rollback()
        raise

    logger.info(
        "Deleted account id=%s name=%r: transactions=%d balance_snapshots=%d "
        "holdings=%d recurring_cash_flows=%d simplefin_tombstone=%s",
        impact.account_id,
        impact.account_name,
        impact.transaction_count,
        impact.balance_snapshot_count,
        impact.holding_count,
        impact.recurring_cash_flow_count,
        impact.creates_tombstone,
    )
    return impact


def normalize_confirmation_name(name: str | None) -> str:
    """Normalize a name for the typed delete confirmation.

    Browsers collapse whitespace when displaying text, so a stored name with a
    double space (SimpleFIN sends some) shows - and copies - with one. Compare
    only what the user can see: Unicode look-alikes folded (NFKC, which also
    turns non-breaking spaces into spaces), invisible format characters such
    as zero-width spaces removed, and whitespace runs collapsed. Spelling and
    capitalization must still match exactly.
    """
    text = unicodedata.normalize("NFKC", name or "")
    text = "".join(ch for ch in text if unicodedata.category(ch) != "Cf")
    return " ".join(text.split())


async def is_simplefin_id_deleted(db: AsyncSession, simplefin_id: str) -> bool:
    return (
        await db.scalar(
            select(DeletedSimpleFINAccount.id).where(
                DeletedSimpleFINAccount.simplefin_id == simplefin_id
            )
        )
    ) is not None


async def _count(db: AsyncSession, stmt) -> int:
    return (await db.scalar(stmt)) or 0
