"""Checks and a preview for merging one account into another (ROADMAP UI-13).

The merge itself is in app/routers/accounts.py (merge_account). This module
holds the checks it makes first, so the review page and the merge refuse the
same cases, and counts what the merge would move, keep or drop.
"""
from dataclasses import dataclass, field

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import (
    Account, AssetClass, BalanceSnapshot, Holding, Property, RecurringCashFlow, Transaction,
)


class MergeError(Exception):
    def __init__(self, message: str, status_code: int = 400):
        super().__init__(message)
        self.status_code = status_code


@dataclass
class MergeImpact:
    transactions: int = 0
    snapshots_moved: int = 0
    snapshots_dropped: int = 0   # the target already has a balance for that day
    holdings: int = 0
    properties: int = 0
    forecast_events: int = 0
    feed: str = "none"           # "handed" (target takes the sync feed), "detached", "none"
    settings_copied: list[str] = field(default_factory=list)


async def check_merge(db: AsyncSession, source: Account | None, target: Account | None) -> None:
    """The merge's refusals, in the same order and with the same messages."""
    if source is None or target is None:
        raise MergeError("Account not found.", 404)
    if source.id == target.id:
        raise MergeError("Choose a different account to merge into.")
    if source.account_type != target.account_type:
        raise MergeError("Accounts must have the same account type to merge safely.")
    target_transaction_ids = select(Transaction.simplefin_id).where(
        Transaction.account_id == target.id, Transaction.simplefin_id.is_not(None))
    collision = await db.scalar(
        select(Transaction.id)
        .where(Transaction.account_id == source.id, Transaction.simplefin_id.in_(target_transaction_ids))
        .limit(1)
    )
    if collision is not None:
        raise MergeError(
            "These accounts contain overlapping SimpleFIN transaction IDs and "
            "cannot be merged automatically. No data has been changed.", 409)


async def assess_merge(db: AsyncSession, source: Account, target: Account) -> MergeImpact:
    async def count(stmt) -> int:
        return int(await db.scalar(stmt) or 0)

    impact = MergeImpact()
    impact.transactions = await count(select(func.count()).where(Transaction.account_id == source.id))
    target_dates = select(BalanceSnapshot.date).where(BalanceSnapshot.account_id == target.id)
    impact.snapshots_dropped = await count(select(func.count()).where(
        BalanceSnapshot.account_id == source.id, BalanceSnapshot.date.in_(target_dates)))
    impact.snapshots_moved = await count(select(func.count()).where(
        BalanceSnapshot.account_id == source.id)) - impact.snapshots_dropped
    impact.holdings = await count(select(func.count()).where(Holding.account_id == source.id))
    impact.properties = await count(select(func.count()).where(Property.loan_account_id == source.id))
    impact.forecast_events = await count(select(func.count()).where(RecurringCashFlow.account_id == source.id))
    if source.simplefin_id:
        impact.feed = "handed" if target.simplefin_id is None and not target.is_manual else "detached"
    copied = impact.settings_copied
    if source.payment_url and not target.payment_url:
        copied.append("payment link")
    if source.payment_due_day and not target.payment_due_day:
        copied.append("payment due day")
    if source.statement_close_day and not target.statement_close_day:
        copied.append("statement close day")
    if source.fixed_monthly_payment is not None and target.fixed_monthly_payment is None:
        copied.append("fixed monthly payment")
    if source.is_retirement and not target.is_retirement:
        copied.append("retirement flag")
    if source.contributions_from_paycheck and not target.contributions_from_paycheck:
        copied.append("paycheck contributions flag")
    if source.show_transactions and not target.show_transactions:
        copied.append("Show Txns")
    if (target.asset_class in {AssetClass.OTHER, AssetClass.NOT_APPLICABLE}
            and source.asset_class not in {AssetClass.OTHER, AssetClass.NOT_APPLICABLE}):
        copied.append("asset class")
    return impact
