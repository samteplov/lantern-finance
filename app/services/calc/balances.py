"""Balances, assets and liabilities, property equity, net-worth snapshots and history.

Part of CalculationService (app/services/calculations.py), ROADMAP ENG-9.
"""
from datetime import date, timedelta
from decimal import Decimal

from sqlalchemy import and_, case, func, select
from sqlalchemy import inspect as sa_inspect
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import IntegrityError

from app.models import (
    Account,
    AccountType,
    BalanceSnapshot,
    Holding,
    NetWorthHistory,
    Property,
)
from app.services.calc.flows import (
    owed_and_credit,
)
from app.services.holdings_value import holdings_total, manual_holdings_values
from app.timeutils import local_today
from app import brand


class BalancesMixin:
    async def _latest_balances(self) -> list[tuple]:
        """(account, latest balance) for every active account, by institution
        and name. Loaded once per service: the dashboard's balance, asset and
        asset-class cards all read it (PERF-1 follow-up)."""
        cached = getattr(self, "_latest", None)
        # Meant for one read-only request per service. A rollback (or a commit,
        # on a session that expires on commit) expires the cached accounts:
        # load again, and forget what was worked out from them. A caller that
        # writes balances and then reads them should use a new service.
        if cached is not None and any(sa_inspect(account).expired for account, _ in cached):
            cached = self._latest = self._holdings = self._linked_loans = None
        if cached is None:
            subq = (
                select(
                    BalanceSnapshot.account_id,
                    func.max(BalanceSnapshot.date).label("max_date"),
                )
                .group_by(BalanceSnapshot.account_id)
                .subquery()
            )
            result = await self.db.execute(
                select(Account, BalanceSnapshot.balance)
                .outerjoin(subq, Account.id == subq.c.account_id)
                .outerjoin(
                    BalanceSnapshot,
                    and_(
                        BalanceSnapshot.account_id == subq.c.account_id,
                        BalanceSnapshot.date == subq.c.max_date,
                    ),
                )
                .where(Account.is_active == True)
                .order_by(Account.institution, Account.name)
            )
            self._latest = list(result.all())
        return self._latest

    async def _holdings_values(self) -> dict:
        """manual_holdings_values for every active account, once per service."""
        rows = await self._latest_balances()  # first: it may reset the cache
        if getattr(self, "_holdings", None) is None:
            self._holdings = await manual_holdings_values(self.db, [account for account, _ in rows])
        return self._holdings

    async def _property_linked_loan_ids(self) -> set:
        if getattr(self, "_linked_loans", None) is not None:
            return self._linked_loans
        result = await self.db.execute(
            select(Property.loan_account_id)
            .where(Property.is_active == True)
            .where(Property.loan_account_id.isnot(None))
        )
        self._linked_loans = {row[0] for row in result}
        return self._linked_loans

    async def _asset_rows(self, result) -> list[tuple]:
        """(account, balance, is_card_credit) for the asset breakdowns.

        Asset accounts, plus a liability's credit (an overpaid synced card,
        C-11), so the pies add up to the dashboard's Total Assets. Property-
        linked loans stay out: equity already counts them.
        """
        linked = await self._property_linked_loan_ids()
        rows = []
        for account, balance in result:
            if account.is_asset:
                rows.append((account, balance, False))
            elif account.id not in linked:
                _, credit = owed_and_credit(account, balance)
                if credit > 0:
                    rows.append((account, credit, True))
        return rows

    async def get_asset_breakdown(self) -> dict:
        """Get breakdown of assets by liquidity and retirement status.

        Categories are mutually exclusive for pie chart:
        - Liquid (non-retirement): Easily accessible, not retirement
        - Retirement: All retirement accounts (regardless of liquidity)
        - Real Estate: Property equity
        - Other Non-Liquid: Non-liquid assets that aren't retirement or real estate
        """
        result = await self._latest_balances()

        # Mutually exclusive categories
        liquid_non_retirement_total = Decimal("0")
        retirement_total = Decimal("0")
        other_non_liquid_total = Decimal("0")

        # For display purposes (not mutually exclusive)
        liquid_total = Decimal("0")
        non_liquid_total = Decimal("0")

        liquid_accounts = []
        non_liquid_accounts = []
        retirement_accounts = []

        rows = await self._asset_rows(result)
        holdings_values = await self._holdings_values()
        for account, balance, is_card_credit in rows:
            # Treat missing balance as 0
            if balance is None:
                balance = Decimal("0")

            # Manual investment accounts are worth their holdings (C-8).
            balance = holdings_values.get(account.id, balance)

            account_data = {
                "id": str(account.id),
                "name": account.name,
                "institution": account.institution,
                "balance": balance,
            }

            # Track liquid vs non-liquid (not mutually exclusive with retirement)
            if is_card_credit:
                # A card credit is cash the bank owes you (C-11).
                liquid_total += balance
                liquid_accounts.append(account_data)
                liquid_non_retirement_total += balance
                continue
            if account.is_liquid:
                liquid_total += balance
                liquid_accounts.append(account_data)
            else:
                non_liquid_total += balance
                non_liquid_accounts.append(account_data)

            # Mutually exclusive categories for pie chart
            if account.is_retirement:
                retirement_total += balance
                retirement_accounts.append(account_data)
            elif account.is_liquid:
                liquid_non_retirement_total += balance
            else:
                other_non_liquid_total += balance

        # Add real estate equity
        property_data = await self.get_property_equity_totals()
        non_liquid_total += property_data["total_equity"]

        return {
            "liquid": {
                "total": liquid_total,
                "accounts": liquid_accounts,
            },
            "non_liquid": {
                "total": non_liquid_total,
                "accounts": non_liquid_accounts,
            },
            "retirement": {
                "total": retirement_total,
                "accounts": retirement_accounts,
            },
            # Mutually exclusive totals for pie chart
            "liquid_non_retirement": liquid_non_retirement_total,
            "other_non_liquid": other_non_liquid_total,
            "real_estate_equity": property_data["total_equity"],
        }

    async def get_asset_class_breakdown(self) -> dict:
        """Get breakdown of assets by asset class (cash, stocks, bonds, etc.)."""
        result = await self._latest_balances()

        # Track totals by asset class
        class_totals: dict[str, Decimal] = {}
        class_accounts: dict[str, list] = {}

        rows = await self._asset_rows(result)
        holdings_values = await self._holdings_values()
        for account, balance, is_card_credit in rows:
            if balance is None:
                balance = Decimal("0")

            # Manual investment accounts are worth their holdings (C-8).
            balance = holdings_values.get(account.id, balance)

            asset_class = "cash" if is_card_credit else account.asset_class.value
            if asset_class not in class_totals:
                class_totals[asset_class] = Decimal("0")
                class_accounts[asset_class] = []

            class_totals[asset_class] += balance
            class_accounts[asset_class].append({
                "id": str(account.id),
                "name": account.name,
                "institution": account.institution,
                "balance": balance,
            })

        # Add real estate equity from properties
        property_data = await self.get_property_equity_totals()
        if property_data["total_equity"] > 0:
            if "real_estate" not in class_totals:
                class_totals["real_estate"] = Decimal("0")
                class_accounts["real_estate"] = []
            class_totals["real_estate"] += property_data["total_equity"]
            # Add properties to the real estate list
            for prop in property_data["properties"]:
                class_accounts["real_estate"].append({
                    "id": prop["id"],
                    "name": prop["name"],
                    "institution": "Property",
                    "balance": prop["equity"],
                })

        # Calculate total and percentages
        total = sum(class_totals.values())

        # Build result with display names and colors
        asset_class_colors = {
            "cash": brand.GOOD,
            "stocks": brand.PRIMARY,
            "bonds": brand.ACCENT,
            "real_estate": brand.VIOLET,
            "crypto": brand.PINK,
            "commodities": brand.ORANGE,
            "mixed": brand.TEAL,
            "other": brand.NEUTRAL,
            "not_applicable": brand.PALE,
        }

        breakdown = []
        for asset_class, amount in sorted(class_totals.items(), key=lambda x: x[1], reverse=True):
            if amount > 0:  # Only include non-zero classes
                breakdown.append({
                    "class": asset_class,
                    "display_name": asset_class.replace("_", " ").title(),
                    "amount": amount,
                    "percentage": (amount / total * 100) if total > 0 else Decimal("0"),
                    "color": asset_class_colors.get(asset_class, brand.NEUTRAL),
                    "accounts": class_accounts[asset_class],
                })

        return {
            "breakdown": breakdown,
            "total": total,
        }

    async def get_property_equity_totals(self) -> dict:
        """Get total property values, loan balances, and equity.

        All values are ownership-adjusted (e.g., 50% ownership = 50% of value/loan/equity).
        Computed once per service (PERF-1): the dashboard asks for it from
        several cards in one request. Callers must not mutate the result.
        """
        if self._property_equity is None:
            self._property_equity = await self._compute_property_equity_totals()
        return self._property_equity

    async def _compute_property_equity_totals(self) -> dict:
        from app.services.property_valuation import PropertyValuationService

        service = PropertyValuationService(self.db)
        properties = await service.get_all_properties_with_equity()

        total_value = Decimal("0")
        total_loans = Decimal("0")
        total_equity = Decimal("0")
        property_list = []

        for p in properties:
            prop = p["property"]
            # Use ownership-adjusted values from the valuation service
            value = p["adjusted_value"] or Decimal("0")
            loan = p["loan_balance"] or Decimal("0")  # Already adjusted in valuation service
            # A property with no value yet still owes its loan. The linked loan
            # is excluded from liabilities elsewhere, so falling back to
            # equity=value (0) would drop the debt from net worth entirely.
            equity = p["equity"] if p["equity"] is not None else value - loan

            total_value += value
            total_loans += loan
            total_equity += equity

            property_list.append({
                "id": str(prop.id),
                "name": prop.name,
                "value": value,
                "loan_balance": loan,
                "equity": equity,
                "ownership_percent": prop.ownership_percent,
            })

        return {
            "properties": property_list,
            "total_value": total_value,
            "total_loans": total_loans,
            "total_equity": total_equity,
        }

    async def get_current_balances(self) -> dict:
        """Get current balance for all active accounts."""
        # Get loan account IDs linked to properties (these are handled in property equity calc)
        property_linked_loan_ids = await self._property_linked_loan_ids()

        result = await self._latest_balances()

        accounts = []
        total_assets = Decimal("0")
        total_liabilities = Decimal("0")

        rows = result
        holdings_values = await self._holdings_values()
        for account, balance in rows:
            # Treat missing balance as 0
            if balance is None:
                balance = Decimal("0")

            # Manual investment accounts are worth their holdings (C-8).
            balance = holdings_values.get(account.id, balance)

            # Check if this loan is linked to a property (handled separately with ownership %)
            is_property_loan = account.id in property_linked_loan_ids

            accounts.append({
                "id": str(account.id),
                "name": account.name,
                "institution": account.institution,
                "type": account.display_type,
                "is_asset": account.is_asset,
                "balance": balance,
                "is_property_loan": is_property_loan,
                # True for assets and for an overpaid synced card (C-11): what
                # Total Assets counts. Templates list assets by this.
                "counts_as_asset": account.is_asset or (
                    not is_property_loan and owed_and_credit(account, balance)[1] > 0
                ),
            })
            if account.is_asset:
                total_assets += balance
            elif not is_property_loan:
                # Only count non-property loans in liabilities
                # Property loans are handled in property equity calculation with ownership %
                owed, credit = owed_and_credit(account, balance)
                total_liabilities += owed
                total_assets += credit

        # Include real estate in totals
        # Add property EQUITY (value - loan, adjusted for ownership %)
        # Property loans are excluded from liabilities above to avoid double-counting
        property_data = await self.get_property_equity_totals()
        total_assets += property_data["total_equity"]

        return {
            "accounts": accounts,
            "total_assets": total_assets,
            "total_liabilities": total_liabilities,
            "net_worth": total_assets - total_liabilities,
        }

    async def get_net_worth_history(self, days: int | None = 90) -> list[dict]:
        """Get net worth history for the past N days, or all history if days is None."""
        query = select(NetWorthHistory).order_by(NetWorthHistory.date)
        if days is not None:
            end_date = local_today()
            start_date = end_date - timedelta(days=days)
            query = query.where(NetWorthHistory.date >= start_date)

        result = await self.db.execute(query)

        return [
            {
                "date": row.date.strftime("%b %d"),
                "full_date": row.date.isoformat(),
                "total_assets": row.total_assets,
                "total_liabilities": row.total_liabilities,
                "net_worth": row.net_worth,
            }
            for row in result.scalars()
        ]

    async def snapshot_daily_account_balances(self, snapshot_date: date) -> dict:
        """Create one balance snapshot per active account for a given date.

        - For manual investment accounts, value is derived from holdings.
        - For other accounts, balance is carried forward from latest known balance <= date.
        """
        accounts_result = await self.db.execute(
            select(Account).where(Account.is_active == True)
        )
        accounts = accounts_result.scalars().all()

        if not accounts:
            return {"snapshot_date": snapshot_date.isoformat(), "accounts_snapshotted": 0}

        account_ids = [account.id for account in accounts]

        latest_balance_subq = (
            select(
                BalanceSnapshot.account_id,
                func.max(BalanceSnapshot.date).label("max_date"),
            )
            .where(
                and_(
                    BalanceSnapshot.account_id.in_(account_ids),
                    BalanceSnapshot.date <= snapshot_date,
                )
            )
            .group_by(BalanceSnapshot.account_id)
            .subquery()
        )

        latest_balances_result = await self.db.execute(
            select(BalanceSnapshot.account_id, BalanceSnapshot.balance)
            .join(
                latest_balance_subq,
                and_(
                    BalanceSnapshot.account_id == latest_balance_subq.c.account_id,
                    BalanceSnapshot.date == latest_balance_subq.c.max_date,
                ),
            )
        )
        latest_balance_map = {row[0]: row[1] for row in latest_balances_result}

        manual_investment_ids = [
            account.id
            for account in accounts
            if account.is_manual and account.account_type == AccountType.INVESTMENT
        ]

        # Holdings that can't all be valued keep the latest balance (C-8): a
        # missing price must never save a lower number into history.
        manual_holdings_value_map = await manual_holdings_values(
            self.db, [account for account in accounts if account.id in set(manual_investment_ids)]
        )

        accounts_snapshotted = 0
        for account in accounts:
            if account.id in manual_holdings_value_map:
                balance = manual_holdings_value_map[account.id]
            else:
                balance = latest_balance_map.get(account.id, Decimal("0"))

            stmt = insert(BalanceSnapshot).values(
                account_id=account.id,
                date=snapshot_date,
                balance=balance,
            )
            stmt = stmt.on_conflict_do_update(
                constraint="uq_account_date",
                set_={"balance": balance},
            )
            await self.db.execute(stmt)
            accounts_snapshotted += 1

        await self.db.commit()
        return {
            "snapshot_date": snapshot_date.isoformat(),
            "accounts_snapshotted": accounts_snapshotted,
        }

    async def calculate_and_save_net_worth(self, snapshot_date: date) -> NetWorthHistory:
        """Calculate and save net worth for a specific date."""
        # Get loan account IDs linked to properties (these are handled in property equity calc)
        property_loans_result = await self.db.execute(
            select(Property.loan_account_id)
            .where(Property.is_active == True)
            .where(Property.loan_account_id.isnot(None))
        )
        property_linked_loan_ids = [row[0] for row in property_loans_result]

        # Get balances closest to the date for each account
        subq = (
            select(
                BalanceSnapshot.account_id,
                func.max(BalanceSnapshot.date).label("max_date"),
            )
            .where(BalanceSnapshot.date <= snapshot_date)
            .group_by(BalanceSnapshot.account_id)
            .subquery()
        )

        manual_investment_condition = and_(
            Account.is_manual == True,
            Account.account_type == AccountType.INVESTMENT,
        )

        # Build query excluding property-linked loans from liabilities.
        # Manual investment accounts are excluded from DB asset totals and
        # re-added from holdings below to avoid double-counting stale snapshots.
        result = await self.db.execute(
            select(
                func.sum(
                    case(
                        (
                            and_(
                                Account.is_asset == True,
                                ~manual_investment_condition,
                            ),
                            BalanceSnapshot.balance,
                        ),
                        # An overpaid synced card or loan is a credit (C-11, owed_and_credit).
                        (
                            and_(
                                Account.is_asset == False,
                                Account.is_manual == False,
                                BalanceSnapshot.balance > 0,
                                ~Account.id.in_(property_linked_loan_ids) if property_linked_loan_ids else True,
                            ),
                            BalanceSnapshot.balance,
                        ),
                        else_=Decimal("0"),
                    )
                ).label("assets"),
                func.sum(
                    case(
                        (
                            and_(Account.is_asset == False, Account.is_manual == False,
                                 BalanceSnapshot.balance > 0),
                            Decimal("0"),
                        ),
                        # Exclude property-linked loans from liabilities
                        (
                            and_(
                                Account.is_asset == False,
                                ~Account.id.in_(property_linked_loan_ids) if property_linked_loan_ids else True,
                            ),
                            func.abs(BalanceSnapshot.balance),
                        ),
                        else_=Decimal("0"),
                    )
                ).label("liabilities"),
            )
            .join(subq, Account.id == subq.c.account_id)
            .join(
                BalanceSnapshot,
                and_(
                    BalanceSnapshot.account_id == subq.c.account_id,
                    BalanceSnapshot.date == subq.c.max_date,
                ),
            )
            .where(Account.is_active == True)
        )

        row = result.one()
        total_assets = row.assets or Decimal("0")
        total_liabilities = row.liabilities or Decimal("0")

        # Add manual investment account values from holdings
        manual_inv_result = await self.db.execute(
            select(Account)
            .where(
                and_(
                    Account.is_active == True,
                    Account.is_manual == True,
                    Account.account_type == AccountType.INVESTMENT,
                )
            )
        )
        manual_inv_ids = [account.id for account in manual_inv_result.scalars()]
        if manual_inv_ids:
            holdings_result = await self.db.execute(
                select(Holding).where(Holding.account_id.in_(manual_inv_ids))
            )
            holdings_by_account: dict = {}
            for h in holdings_result.scalars():
                holdings_by_account.setdefault(h.account_id, []).append(h)

            # Accounts with no holdings are valued from their latest balance
            # snapshot, matching get_current_balances on the dashboard.
            no_holdings_ids = [i for i in manual_inv_ids if i not in holdings_by_account]
            if no_holdings_ids:
                fallback_result = await self.db.execute(
                    select(func.coalesce(func.sum(BalanceSnapshot.balance), Decimal("0")))
                    .join(
                        subq,
                        and_(
                            BalanceSnapshot.account_id == subq.c.account_id,
                            BalanceSnapshot.date == subq.c.max_date,
                        ),
                    )
                    .where(BalanceSnapshot.account_id.in_(no_holdings_ids))
                )
                total_assets += fallback_result.scalar() or Decimal("0")

            for holdings in holdings_by_account.values():
                # C-8: unpriced at cost basis; if any can't be valued, the
                # account's latest snapshot, as for accounts without holdings.
                value = holdings_total(holdings)
                if value is not None:
                    total_assets += value
                else:
                    fallback = await self.db.scalar(
                        select(BalanceSnapshot.balance).join(
                            subq,
                            and_(
                                BalanceSnapshot.account_id == subq.c.account_id,
                                BalanceSnapshot.date == subq.c.max_date,
                            ),
                        ).where(BalanceSnapshot.account_id == holdings[0].account_id)
                    )
                    total_assets += fallback or Decimal("0")

        # Add property EQUITY to assets (already adjusted for ownership %)
        # Property loans are excluded from liabilities above to avoid double-counting
        property_data = await self.get_property_equity_totals()
        total_assets += property_data["total_equity"]

        # Upsert net worth record (daily snapshots)
        existing = await self.db.execute(
            select(NetWorthHistory).where(NetWorthHistory.date == snapshot_date)
        )
        nw = existing.scalar_one_or_none()

        if nw:
            nw.total_assets = total_assets
            nw.total_liabilities = total_liabilities
            nw.net_worth = total_assets - total_liabilities
        else:
            nw = NetWorthHistory(
                date=snapshot_date,
                total_assets=total_assets,
                total_liabilities=total_liabilities,
                net_worth=total_assets - total_liabilities,
            )
            self.db.add(nw)

        try:
            await self.db.commit()
        except IntegrityError:
            # Another job inserted today's row between our select and insert
            # (sync, price refresh and the snapshot can now overlap, C-11).
            # Ours is computed from the newer data, so it wins.
            await self.db.rollback()
            nw = (await self.db.execute(
                select(NetWorthHistory).where(NetWorthHistory.date == snapshot_date)
            )).scalar_one()
            nw.total_assets = total_assets
            nw.total_liabilities = total_liabilities
            nw.net_worth = total_assets - total_liabilities
            await self.db.commit()
        return nw

    async def _get_net_worth_row_on_or_before(self, target_date: date) -> NetWorthHistory | None:
        result = await self.db.execute(
            select(NetWorthHistory)
            .where(NetWorthHistory.date <= target_date)
            .order_by(NetWorthHistory.date.desc())
            .limit(1)
        )
        return result.scalar_one_or_none()

    async def get_balance_change_snapshot(self, window_days: int) -> dict:
        """Get assets/liabilities/net-worth change over a window based on net worth history."""
        latest_row = await self._get_net_worth_row_on_or_before(local_today())
        if not latest_row:
            return {
                "has_data": False,
                "as_of_date": None,
                "window_days": window_days,
                "assets_change": None,
                "liabilities_change": None,
                "net_worth_change": None,
                "assets_sparkline": [],
                "liabilities_sparkline": [],
                "net_worth_sparkline": [],
            }

        prior_target = latest_row.date - timedelta(days=window_days)
        prior_row = await self._get_net_worth_row_on_or_before(prior_target)
        if not prior_row:
            return {
                "has_data": True,
                "as_of_date": latest_row.date.isoformat(),
                "window_days": window_days,
                "assets_change": None,
                "liabilities_change": None,
                "net_worth_change": None,
                "assets_sparkline": [],
                "liabilities_sparkline": [],
                "net_worth_sparkline": [],
            }

        series_result = await self.db.execute(
            select(NetWorthHistory)
            .where(
                and_(
                    NetWorthHistory.date >= prior_row.date,
                    NetWorthHistory.date <= latest_row.date,
                )
            )
            .order_by(NetWorthHistory.date)
        )
        series_rows = list(series_result.scalars())

        return {
            "has_data": True,
            "as_of_date": latest_row.date.isoformat(),
            "window_days": window_days,
            "assets_change": latest_row.total_assets - prior_row.total_assets,
            "liabilities_change": latest_row.total_liabilities - prior_row.total_liabilities,
            "net_worth_change": latest_row.net_worth - prior_row.net_worth,
            "assets_sparkline": [float(row.total_assets) for row in series_rows],
            "liabilities_sparkline": [float(row.total_liabilities) for row in series_rows],
            "net_worth_sparkline": [float(row.net_worth) for row in series_rows],
        }
