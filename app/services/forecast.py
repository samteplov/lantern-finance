from calendar import monthrange
from datetime import date, timedelta
from decimal import Decimal

from sqlalchemy import and_, func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.models import Account, BalanceSnapshot, RecurringCashFlow, Transaction
from app.timeutils import local_today, utc_to_local_date


FREQUENCIES = {
    "once": "One time",
    "weekly": "Weekly",
    "biweekly": "Every 2 weeks",
    "monthly": "Monthly",
    "annually": "Annually",
}


def _nth_occurrence(anchor: date, frequency: str, n: int) -> date:
    """The n-th occurrence (n=0 is the anchor itself) of a recurring event.

    Computed from the anchor each time rather than by stepping from the
    previous occurrence: stepping clamps permanently, so an event on the 31st
    would become Jan 31 -> Feb 28 -> Mar 28 -> ... forever.
    """
    if frequency == "weekly":
        return anchor + timedelta(days=7 * n)
    if frequency == "biweekly":
        return anchor + timedelta(days=14 * n)
    months = 12 * n if frequency == "annually" else n
    total = anchor.month - 1 + months
    year, month = anchor.year + total // 12, total % 12 + 1
    return date(year, month, min(anchor.day, monthrange(year, month)[1]))


class ForecastService:
    def __init__(self, db: AsyncSession):
        self.db = db

    async def _liquid_accounts(self, account_id=None) -> list[tuple[Account, Decimal]]:
        latest_date = (
            select(
                BalanceSnapshot.account_id,
                func.max(BalanceSnapshot.date).label("latest_date"),
            )
            .group_by(BalanceSnapshot.account_id)
            .subquery()
        )
        result = await self.db.execute(
            select(Account, BalanceSnapshot.balance)
            .outerjoin(latest_date, Account.id == latest_date.c.account_id)
            .outerjoin(
                BalanceSnapshot,
                and_(
                    BalanceSnapshot.account_id == latest_date.c.account_id,
                    BalanceSnapshot.date == latest_date.c.latest_date,
                ),
            )
            .where(
                Account.is_active.is_(True),
                Account.is_asset.is_(True),
                Account.is_liquid.is_(True),
                *([Account.id == account_id] if account_id else []),
            )
            .order_by(Account.name)
        )
        return [(account, balance or Decimal("0")) for account, balance in result]

    async def get_forecast(self, days: int = 90, account_id=None) -> dict:
        days = max(1, min(int(days), 365))
        today = local_today()
        end_date = today + timedelta(days=days)
        accounts = await self._liquid_accounts(account_id)
        account_ids = {account.id for account, _ in accounts}
        # C-16: a balance already includes everything up to the day it was
        # read. For a synced account that is the last sync, not today: events
        # between then and today haven't reached the balance yet, and events up
        # to that day already have. Manual balances count as of today.
        # The bank's balance date can be older than the sync (a broken
        # connection keeps returning the last balance), so take the earlier.
        as_of = {}
        counted_after = {}  # occurrences after this day count
        for account, _ in accounts:
            if account.is_manual:
                # A manual balance isn't read on a schedule: count today's
                # events, as before (C-16 changes synced accounts only).
                as_of[account.id] = today
                counted_after[account.id] = today - timedelta(days=1)
                continue
            known = [d for d in (utc_to_local_date(account.last_synced_at), account.last_balance_date) if d]
            as_of[account.id] = counted_after[account.id] = min([*known, today])
        earliest_as_of = min(as_of.values(), default=today)

        events_result = await self.db.execute(
            select(RecurringCashFlow).options(selectinload(RecurringCashFlow.account))
            .where(
                RecurringCashFlow.active.is_(True),
                RecurringCashFlow.next_date <= end_date,
                RecurringCashFlow.account_id.in_(account_ids) if account_ids else False,
            )
            .order_by(RecurringCashFlow.next_date, RecurringCashFlow.name)
        )
        events = list(events_result.scalars())

        daily_events: dict[date, list[dict]] = {}
        past_one_time = []
        already_in_balance = []  # due today, after today's sync: assumed posted

        def add(event, occurrence):
            # Due since the balance was read but before today: it lands today.
            daily_events.setdefault(max(occurrence, today), []).append(
                {
                    "id": str(event.id),
                    "name": event.name,
                    "amount": Decimal(event.amount),
                    "account_id": str(event.account_id),
                    "account_name": event.account.name,
                    "date": occurrence,
                }
            )

        for event in events:
            counted_from = counted_after.get(event.account_id, today)
            if event.frequency == "once":
                if counted_from < event.next_date <= end_date:
                    add(event, event.next_date)
                elif event.next_date == today:
                    already_in_balance.append(event)
                elif event.next_date <= counted_from:
                    # Already due when the balance was read: either it posted or it
                    # never will. Not counted, but shown instead of vanishing.
                    past_one_time.append(event)
                continue
            anchor = event.next_date
            n = 0
            occurrence = anchor
            # Move old schedules forward before generating the requested window.
            while occurrence <= counted_from:
                if occurrence == today:
                    already_in_balance.append(event)
                n += 1
                occurrence = _nth_occurrence(anchor, event.frequency, n)
            while occurrence <= end_date:
                add(event, occurrence)
                n += 1
                occurrence = _nth_occurrence(anchor, event.frequency, n)

        balances = {str(account.id): balance for account, balance in accounts}
        total_starting_balance = sum(balances.values(), Decimal("0"))
        points = []
        current = total_starting_balance
        for offset in range(days + 1):
            point_date = today + timedelta(days=offset)
            day_events = daily_events.get(point_date, [])
            current += sum((event["amount"] for event in day_events), Decimal("0"))
            points.append(
                {
                    "date": point_date,
                    "balance": current,
                    "events": day_events,
                }
            )

        upcoming_events = [event for day in points for event in day["events"]]
        lowest = min(points, key=lambda point: point["balance"]) if points else None
        return {
            "today": today,
            "end_date": end_date,
            "days": days,
            "accounts": [
                {
                    "id": str(account.id),
                    "name": account.name,
                    "balance": balance,
                    "as_of": as_of[account.id],
                    # More than a day old, or the last sync failed: the line may be off.
                    "stale": as_of[account.id] < today - timedelta(days=1) or bool(account.last_sync_error),
                }
                for account, balance in accounts
            ],
            "balance_as_of": earliest_as_of,
            "stale_accounts": [
                account.name for account, _ in accounts
                if as_of[account.id] < today - timedelta(days=1) or account.last_sync_error
            ],
            "past_one_time_events": past_one_time,
            "already_in_balance_events": already_in_balance,
            "events": upcoming_events,
            "points": points,
            "chart_points": [
                {"x": point["date"].isoformat(), "y": float(point["balance"])}
                for point in points
            ],
            # Markers on the chart (UI-43): each day with events, labelled.
            "chart_events": [
                {"x": point["date"].isoformat(), "y": float(point["balance"]),
                 "labels": [f'{event["name"]}: {"+" if event["amount"] > 0 else "-"}${abs(event["amount"]):,.2f}'
                            for event in point["events"]]}
                for point in points if point["events"]
            ],
            "chart_lowest": (
                {"x": lowest["date"].isoformat(), "y": float(lowest["balance"])} if lowest else None
            ),
            "starting_balance": total_starting_balance,
            "ending_balance": points[-1]["balance"] if points else total_starting_balance,
            "lowest_balance": lowest["balance"] if lowest else total_starting_balance,
            "lowest_date": lowest["date"] if lowest else today,
        }

    async def get_active_events(self, account_id=None) -> list[RecurringCashFlow]:
        result = await self.db.execute(
            select(RecurringCashFlow)
            .options(selectinload(RecurringCashFlow.account))
            .where(
                RecurringCashFlow.active.is_(True),
                *([RecurringCashFlow.account_id == account_id] if account_id else []),
            )
            .order_by(RecurringCashFlow.next_date, RecurringCashFlow.name)
        )
        return list(result.scalars())

    async def get_transaction_candidates(self, limit: int = 100) -> list[Transaction]:
        result = await self.db.execute(
            select(Transaction)
            .join(Account, Transaction.account_id == Account.id)
            .where(
                Transaction.is_hidden.is_(False),
                Transaction.is_transfer.is_(False),
                Account.is_active.is_(True),
                Account.is_asset.is_(True),
                Account.is_liquid.is_(True),
            )
            .options(selectinload(Transaction.account))
            .order_by(Transaction.date.desc(), Transaction.created_at.desc())
            .limit(limit)
        )
        return list(result.scalars())
