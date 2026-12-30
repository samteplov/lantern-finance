"""What a manual investment account is worth from its holdings (ROADMAP C-8, PERF-2).

A holding with no price (added while Yahoo was rate-limited, or a fund
yfinance doesn't know) counted as $0, so the account looked smaller on every
page, and the daily snapshot saved the lower number into history. Now:

- a holding with no price counts at its cost basis, when it has one;
- if any holding has neither, the account's holdings can't be valued, so the
  caller keeps the account's last known balance (its latest snapshot), and the
  daily snapshot doesn't write a lower number.

One query for every account, instead of one per account.
"""
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import AccountType, Holding


def holding_value(holding: Holding) -> Decimal | None:
    """Market value, or cost basis when unpriced, or None when neither is known.

    A cost basis of 0 counts as unknown, as on the holdings form: valuing an
    unpriced holding at $0 is the drop this module exists to prevent.
    """
    if holding.last_price is not None:
        return holding.market_value
    return holding.cost_basis or None


def holdings_total(holdings) -> Decimal | None:
    """Sum of holding_value(), or None if any holding can't be valued."""
    total = Decimal("0")
    for holding in holdings:
        value = holding_value(holding)
        if value is None:
            return None
        total += value
    return total


def is_holdings_account(account) -> bool:
    return bool(account.is_manual) and account.account_type == AccountType.INVESTMENT


async def manual_holdings_values(db: AsyncSession, accounts) -> dict:
    """{account_id: value} for manual investment accounts whose holdings can all
    be valued. Accounts without holdings, or with one that can't be valued, are
    left out: use their latest balance snapshot."""
    ids = [account.id for account in accounts if is_holdings_account(account)]
    if not ids:
        return {}
    by_account: dict = {}
    for holding in (await db.scalars(select(Holding).where(Holding.account_id.in_(ids)))).all():
        by_account.setdefault(holding.account_id, []).append(holding)
    values = {}
    for account_id, holdings in by_account.items():
        total = holdings_total(holdings)
        if total is not None:
            values[account_id] = total
    return values
