import asyncio
import uuid
from datetime import date, timedelta
from decimal import Decimal

from sqlalchemy import and_, case, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.price_age import price_is_stale
from app.models import Account, AccountType, BalanceSnapshot, Category, Holding, Transaction
from app.services.calculations import flow_amount, flow_amount_expr, floor0
from app.services.stock_prices import StockPriceService
from app.services.holdings_value import holding_value
from app.timeutils import local_today, utcnow
from app import brand

HOLDING_CLASS_LABELS = {
    Holding.HOLDING_CLASS_UNCATEGORIZED: "Uncategorized",
    Holding.HOLDING_CLASS_LARGE_CAP: "Large Cap",
    Holding.HOLDING_CLASS_MID_CAP: "Mid Cap",
    Holding.HOLDING_CLASS_SMALL_CAP: "Small Cap",
    Holding.HOLDING_CLASS_INTERNATIONAL: "International",
    Holding.HOLDING_CLASS_BOND: "Bond",
    Holding.HOLDING_CLASS_CASH: "Cash",
    Holding.HOLDING_CLASS_REIT: "REIT",
    Holding.HOLDING_CLASS_CRYPTO: "Crypto",
    Holding.HOLDING_CLASS_OTHER: "Other",
}

ACCOUNT_CHART_COLORS = list(brand.SERIES)

HOLDING_PERFORMANCE_WINDOWS = {"1d", "7d", "1m", "3m", "6m", "1y"}
ACCOUNT_PERFORMANCE_WINDOWS = {
    "1m": 30,
    "3m": 90,
    "6m": 180,
    "1y": 365,
    "all": None,
}


class InvestmentAnalyticsService:
    def __init__(self, db: AsyncSession):
        self.db = db

    @staticmethod
    def _normalize_retirement_filter(raw: str | None) -> str:
        normalized = (raw or "all").lower()
        if normalized == "retirement":
            return "retirement"
        if normalized in {"non_retirement", "non-retirement"}:
            return "non_retirement"
        return "all"

    @staticmethod
    def _normalize_holding_window(raw: str | None) -> str:
        normalized = (raw or "7d").lower()
        if normalized not in HOLDING_PERFORMANCE_WINDOWS:
            return "7d"
        return normalized

    @staticmethod
    def _normalize_account_window(raw: str | None) -> str:
        normalized = (raw or "6m").lower()
        if normalized not in ACCOUNT_PERFORMANCE_WINDOWS:
            return "6m"
        return normalized

    async def get_page_data(
        self,
        retirement_filter: str | None = None,
        performance_window: str | None = None,
        account_performance_window: str | None = None,
    ) -> dict:
        normalized_filter = self._normalize_retirement_filter(retirement_filter)
        normalized_holding_window = self._normalize_holding_window(performance_window)
        normalized_account_window = self._normalize_account_window(account_performance_window)

        rows = await self._get_account_holding_rows(normalized_filter)
        if not rows:
            return self._empty_page_data(
                normalized_filter,
                normalized_holding_window,
                normalized_account_window,
            )

        (
            account_summaries,
            holdings,
            ticker_breakdown,
            class_breakdown,
            total_value,
            total_known_value,
            priced_holdings,
        ) = self._build_holdings_summary(rows)
        quality_summary = self._build_quality_summary(
            holdings,
            account_summaries,
            priced_holdings,
        )

        account_performance_rows, account_performance_start, account_performance_end = (
            await self._build_account_performance_rows(
                account_summaries,
                normalized_account_window,
            )
        )
        account_performance_chart = await self._build_account_performance_chart(
            account_summaries,
            account_performance_start,
            account_performance_end,
        )
        performance_rows = await self._build_top_holding_performance_rows(
            holdings,
            normalized_holding_window,
        )
        monthly_flow_trend = await self._build_monthly_flow_trend(normalized_filter)

        return {
            "retirement_filter": normalized_filter,
            "performance_window": normalized_holding_window,
            "account_performance_window": normalized_account_window,
            "account_performance_rows": account_performance_rows,
            "account_performance_start": account_performance_start,
            "account_performance_end": account_performance_end,
            "account_performance_chart": account_performance_chart,
            "account_summaries": account_summaries,
            "holdings": holdings,
            "performance_rows": performance_rows,
            "ticker_breakdown": ticker_breakdown,
            "class_breakdown": class_breakdown,
            "total_value": total_value,
            "total_known_value": total_known_value,
            "priced_holdings": priced_holdings,
            "total_holdings": len(holdings),
            "quality_summary": quality_summary,
            "monthly_flow_trend": monthly_flow_trend,
        }

    @staticmethod
    def _empty_page_data(
        retirement_filter: str,
        performance_window: str,
        account_performance_window: str,
    ) -> dict:
        return {
            "retirement_filter": retirement_filter,
            "performance_window": performance_window,
            "account_performance_window": account_performance_window,
            "account_performance_rows": [],
            "account_performance_start": None,
            "account_performance_end": None,
            "account_performance_chart": {"series": []},
            "account_summaries": [],
            "holdings": [],
            "performance_rows": [],
            "ticker_breakdown": [],
            "class_breakdown": [],
            "total_value": Decimal("0"),
            "total_known_value": Decimal("0"),
            "priced_holdings": 0,
            "total_holdings": 0,
            "quality_summary": {
                "price_coverage_pct": Decimal("0"),
                "unpriced_holdings": 0,
                "stale_priced_holdings": 0,
                "largest_delta": None,
            },
            "monthly_flow_trend": {"points": [], "start": None, "end": None},
        }

    async def _get_account_holding_rows(self, retirement_filter: str) -> list:
        latest_balance_subq = (
            select(
                BalanceSnapshot.account_id,
                func.max(BalanceSnapshot.date).label("max_date"),
            )
            .group_by(BalanceSnapshot.account_id)
            .subquery()
        )

        query = (
            select(Account, Holding, BalanceSnapshot.balance)
            .join(Holding, Holding.account_id == Account.id)
            .outerjoin(latest_balance_subq, Account.id == latest_balance_subq.c.account_id)
            .outerjoin(
                BalanceSnapshot,
                and_(
                    BalanceSnapshot.account_id == latest_balance_subq.c.account_id,
                    BalanceSnapshot.date == latest_balance_subq.c.max_date,
                ),
            )
            .where(Account.is_active == True)
            .order_by(Account.institution, Account.name, Holding.ticker)
        )

        if retirement_filter == "retirement":
            query = query.where(Account.is_retirement == True)
        elif retirement_filter == "non_retirement":
            query = query.where(Account.is_retirement == False)

        result = await self.db.execute(query)
        return result.all()

    @staticmethod
    def _build_holdings_summary(rows: list) -> tuple[list, list, list, list, Decimal, Decimal, int]:
        account_map: dict[str, dict] = {}
        ticker_totals: dict[str, Decimal] = {}
        class_totals: dict[str, Decimal] = {}
        holdings = []

        total_value = Decimal("0")
        total_known_value = Decimal("0")
        priced_holdings = 0

        for account, holding, balance in rows:
            account_id = str(account.id)
            market_value = holding.market_value
            # C-8: totals count an unpriced holding at its cost basis, as every
            # other page does; coverage (known value, priced count) stays priced-only.
            value = holding_value(holding)

            if market_value is not None:
                total_known_value += market_value
                priced_holdings += 1
            if value is not None:
                total_value += value
                ticker_totals[holding.ticker] = ticker_totals.get(holding.ticker, Decimal("0")) + value
                class_key = holding.holding_class or Holding.HOLDING_CLASS_UNCATEGORIZED
                class_totals[class_key] = class_totals.get(class_key, Decimal("0")) + value

            if account_id not in account_map:
                account_map[account_id] = {
                    "id": account_id,
                    "name": account.name,
                    "institution": account.institution,
                    "is_manual": account.is_manual,
                    "balance": balance,
                    "holdings_value": Decimal("0"),
                    "holdings_count": 0,
                }

            if value is not None:
                account_map[account_id]["holdings_value"] += value
            account_map[account_id]["holdings_count"] += 1

            holdings.append(
                {
                    "id": str(holding.id),
                    "account_id": account_id,
                    "account_name": account.name,
                    "ticker": holding.ticker,
                    "name": holding.name,
                    "shares": holding.shares,
                    "price": holding.last_price,
                    "price_source": holding.price_source,
                    "holding_class": holding.holding_class,
                    "market_value": market_value,
                    "cost_basis": holding.cost_basis,
                    "gain_loss": holding.gain_loss,
                    "gain_loss_percent": holding.gain_loss_percent,
                    "last_price_updated": holding.last_price_updated,
                }
            )

        account_summaries = list(account_map.values())
        for summary in account_summaries:
            balance = summary["balance"]
            summary["delta"] = (balance - summary["holdings_value"]) if balance is not None else None
        account_summaries.sort(key=lambda row: row["holdings_value"], reverse=True)

        ticker_breakdown = [
            {"ticker": ticker, "amount": amount}
            for ticker, amount in sorted(ticker_totals.items(), key=lambda item: item[1], reverse=True)
        ]
        class_breakdown = [
            {
                "holding_class": class_name,
                "label": HOLDING_CLASS_LABELS.get(class_name, class_name.replace("_", " ").title()),
                "amount": amount,
            }
            for class_name, amount in sorted(class_totals.items(), key=lambda item: item[1], reverse=True)
        ]

        return (
            account_summaries,
            holdings,
            ticker_breakdown,
            class_breakdown,
            total_value,
            total_known_value,
            priced_holdings,
        )

    @staticmethod
    def _build_quality_summary(
        holdings: list[dict],
        account_summaries: list[dict],
        priced_holdings: int,
    ) -> dict:
        total_holdings = len(holdings)
        unpriced_holdings = max(total_holdings - priced_holdings, 0)
        price_coverage_pct = (
            (Decimal(priced_holdings) / Decimal(total_holdings)) * Decimal("100")
            if total_holdings > 0
            else Decimal("0")
        )

        stale_priced_holdings = sum(
            1
            for holding in holdings
            if holding.get("price") is not None
            and price_is_stale(holding.get("last_price_updated"))
        )

        largest_delta_account = None
        delta_candidates = [
            account for account in account_summaries if account.get("delta") is not None
        ]
        if delta_candidates:
            largest_delta_account = max(
                delta_candidates,
                key=lambda account: abs(account["delta"]),
            )

        return {
            "price_coverage_pct": price_coverage_pct,
            "unpriced_holdings": unpriced_holdings,
            "stale_priced_holdings": stale_priced_holdings,
            "largest_delta": {
                "name": largest_delta_account["name"],
                "delta": largest_delta_account["delta"],
            }
            if largest_delta_account
            else None,
        }

    @staticmethod
    def _flow_match_clauses():
        flow_type = func.coalesce(
            Category.investment_flow_type,
            Category.INVESTMENT_FLOW_NONE,
        )
        contribution_match = flow_type.in_(
            [
                Category.INVESTMENT_FLOW_CONTRIBUTION,
                Category.INVESTMENT_FLOW_EMPLOYER_MATCH,
            ]
        )
        withdrawal_match = flow_type == Category.INVESTMENT_FLOW_WITHDRAWAL
        return contribution_match, withdrawal_match

    async def _resolve_period_bounds(
        self,
        account_uuid_ids: list[uuid.UUID],
        window: str,
    ) -> tuple[date, date]:
        normalized_window = self._normalize_account_window(window)
        period_end = local_today()
        days = ACCOUNT_PERFORMANCE_WINDOWS[normalized_window]
        if days is not None:
            return period_end - timedelta(days=days), period_end

        earliest_result = await self.db.execute(
            select(func.min(BalanceSnapshot.date)).where(
                BalanceSnapshot.account_id.in_(account_uuid_ids)
            )
        )
        earliest_date = earliest_result.scalar_one_or_none()
        return earliest_date or period_end, period_end

    @staticmethod
    def _month_start(value: date) -> date:
        return date(value.year, value.month, 1)

    @staticmethod
    def _shift_month(value: date, months: int) -> date:
        month_offset = (value.month - 1) + months
        year = value.year + month_offset // 12
        month = (month_offset % 12) + 1
        return date(year, month, 1)

    async def _snapshot_bounds(
        self,
        account_uuid_ids: list[uuid.UUID],
        period_start: date,
        period_end: date,
    ) -> tuple[dict, dict]:
        """Each account's start and end snapshots for a performance window.

        Start is the last snapshot on or before period_start, or for an account
        with none (opened mid-period) its first snapshot in the window
        ("inferred"). End is the last snapshot on or before period_end.
        """
        account_ids = [str(account_id) for account_id in account_uuid_ids]
        end_subq = (
            select(
                BalanceSnapshot.account_id,
                func.max(BalanceSnapshot.date).label("max_date"),
            )
            .where(
                and_(
                    BalanceSnapshot.account_id.in_(account_uuid_ids),
                    BalanceSnapshot.date <= period_end,
                )
            )
            .group_by(BalanceSnapshot.account_id)
            .subquery()
        )
        end_rows_result = await self.db.execute(
            select(
                BalanceSnapshot.account_id,
                BalanceSnapshot.balance,
                BalanceSnapshot.date,
            ).join(
                end_subq,
                and_(
                    BalanceSnapshot.account_id == end_subq.c.account_id,
                    BalanceSnapshot.date == end_subq.c.max_date,
                ),
            )
        )
        end_map = {
            str(account_id): {"balance": balance or Decimal("0"), "date": snap_date}
            for account_id, balance, snap_date in end_rows_result
        }

        start_subq = (
            select(
                BalanceSnapshot.account_id,
                func.max(BalanceSnapshot.date).label("max_date"),
            )
            .where(
                and_(
                    BalanceSnapshot.account_id.in_(account_uuid_ids),
                    BalanceSnapshot.date <= period_start,
                )
            )
            .group_by(BalanceSnapshot.account_id)
            .subquery()
        )
        start_rows_result = await self.db.execute(
            select(
                BalanceSnapshot.account_id,
                BalanceSnapshot.balance,
                BalanceSnapshot.date,
            ).join(
                start_subq,
                and_(
                    BalanceSnapshot.account_id == start_subq.c.account_id,
                    BalanceSnapshot.date == start_subq.c.max_date,
                ),
            )
        )
        start_map = {
            str(account_id): {"balance": balance or Decimal("0"), "date": snap_date, "is_inferred": False}
            for account_id, balance, snap_date in start_rows_result
        }

        missing_start_ids = [account_id for account_id in account_ids if account_id not in start_map]
        if missing_start_ids:
            missing_uuid_ids = [uuid.UUID(account_id) for account_id in missing_start_ids]
            fallback_subq = (
                select(
                    BalanceSnapshot.account_id,
                    func.min(BalanceSnapshot.date).label("min_date"),
                )
                .where(
                    and_(
                        BalanceSnapshot.account_id.in_(missing_uuid_ids),
                        BalanceSnapshot.date >= period_start,
                        BalanceSnapshot.date <= period_end,
                    )
                )
                .group_by(BalanceSnapshot.account_id)
                .subquery()
            )
            fallback_rows_result = await self.db.execute(
                select(
                    BalanceSnapshot.account_id,
                    BalanceSnapshot.balance,
                    BalanceSnapshot.date,
                ).join(
                    fallback_subq,
                    and_(
                        BalanceSnapshot.account_id == fallback_subq.c.account_id,
                        BalanceSnapshot.date == fallback_subq.c.min_date,
                    ),
                )
            )
            for account_id, balance, snap_date in fallback_rows_result:
                start_map[str(account_id)] = {
                    "balance": balance or Decimal("0"),
                    "date": snap_date,
                    "is_inferred": True,
                }

        return start_map, end_map

    @staticmethod
    def _flow_window(start_info, end_info, period_start: date, period_end: date) -> tuple[date, date]:
        """Flows that count against a row: after its start snapshot's date,
        through its end snapshot's date (C-6, C-20).

        A snapshot is the balance at the end of its day, so a deposit dated that
        day is already in it. Counting from period_start instead subtracted a
        deposit twice when it fell on the start day (C-20), or when an account's
        start was its first snapshot later in the window (C-6, a $10k opening
        deposit showing as a -$10k gain); counting through period_end subtracted
        deposits not yet in an older end balance.
        """
        if start_info and end_info:
            return start_info["date"], end_info["date"]
        return period_start - timedelta(days=1), period_end

    async def _build_account_performance_rows(
        self,
        account_summaries: list[dict],
        window: str,
    ) -> tuple[list[dict], date, date]:
        if not account_summaries:
            today = local_today()
            return [], today, today

        account_ids = [summary["id"] for summary in account_summaries]
        account_uuid_ids = [uuid.UUID(account_id) for account_id in account_ids]

        period_start, period_end = await self._resolve_period_bounds(
            account_uuid_ids,
            window,
        )

        start_map, end_map = await self._snapshot_bounds(account_uuid_ids, period_start, period_end)

        contribution_match, withdrawal_match = self._flow_match_clauses()

        windows = {
            account_id: self._flow_window(start_map.get(account_id), end_map.get(account_id),
                                          period_start, period_end)
            for account_id in account_ids
        }
        earliest_after = min(after for after, _ in windows.values())
        flow_rows_result = await self.db.execute(
            select(
                Transaction.account_id,
                Transaction.date,
                func.coalesce(
                    func.sum(
                        case(
                            # C-4: by direction, unfloored: a reversal really
                            # took the money back out, and the gain math needs that.
                            (contribution_match, flow_amount_expr()),
                            else_=Decimal("0"),
                        )
                    ),
                    Decimal("0"),
                ).label("contributions"),
                func.coalesce(
                    func.sum(
                        case(
                            (withdrawal_match, flow_amount_expr()),
                            else_=Decimal("0"),
                        )
                    ),
                    Decimal("0"),
                ).label("withdrawals"),
            )
            .join(Account, Transaction.account_id == Account.id)
            .outerjoin(Category, Transaction.category_id == Category.id)
            .where(
                and_(
                    Transaction.account_id.in_(account_uuid_ids),
                    Transaction.date > earliest_after,
                    Transaction.date <= period_end,
                    Transaction.is_transfer == False,
                    Transaction.is_hidden == False,
                )
            )
            .group_by(Transaction.account_id, Transaction.date)
        )
        flow_map: dict[str, dict] = {}
        for account_id, flow_date, contributions, withdrawals in flow_rows_result:
            key = str(account_id)
            after, through = windows[key]
            if not after < flow_date <= through:
                continue
            entry = flow_map.setdefault(key, {"contributions": Decimal("0"), "withdrawals": Decimal("0")})
            entry["contributions"] += contributions or Decimal("0")
            entry["withdrawals"] += withdrawals or Decimal("0")

        performance_rows = []
        for summary in account_summaries:
            account_id = summary["id"]
            start_info = start_map.get(account_id)
            end_info = end_map.get(account_id)
            flow_info = flow_map.get(account_id, {})

            start_balance = start_info["balance"] if start_info else None
            end_balance = end_info["balance"] if end_info else None
            contributions = flow_info.get("contributions", Decimal("0"))
            withdrawals = flow_info.get("withdrawals", Decimal("0"))
            net_contributions = contributions - withdrawals

            gain_loss = None
            return_pct = None
            if start_balance is not None and end_balance is not None:
                gain_loss = end_balance - start_balance - net_contributions
                invested_base = start_balance + (net_contributions / Decimal("2"))
                if invested_base > 0:
                    return_pct = (gain_loss / invested_base) * Decimal("100")

            performance_rows.append(
                {
                    "id": account_id,
                    "name": summary["name"],
                    "institution": summary["institution"],
                    "is_manual": summary["is_manual"],
                    "start_balance": start_balance,
                    "start_date": start_info["date"] if start_info else None,
                    "start_inferred": start_info["is_inferred"] if start_info else False,
                    "end_balance": end_balance,
                    "end_date": end_info["date"] if end_info else None,
                    "contributions": contributions,
                    "withdrawals": withdrawals,
                    "net_contributions": net_contributions,
                    "gain_loss": gain_loss,
                    "return_pct": return_pct,
                }
            )

        performance_rows.sort(
            key=lambda row: row["end_balance"] if row["end_balance"] is not None else Decimal("-1"),
            reverse=True,
        )
        return performance_rows, period_start, period_end

    async def _build_monthly_flow_trend(
        self,
        retirement_filter: str,
        months: int = 12,
    ) -> dict:
        current_month = self._month_start(local_today())
        month_sequence = [
            self._shift_month(current_month, -(months - 1 - idx))
            for idx in range(months)
        ]
        month_start = month_sequence[0]
        period_end = local_today()

        month_bucket = func.date_trunc("month", Transaction.date).label("month_bucket")
        retirement_filter_clause = True
        if retirement_filter == "retirement":
            retirement_filter_clause = Account.is_retirement == True
        elif retirement_filter == "non_retirement":
            retirement_filter_clause = Account.is_retirement == False

        monthly_rows_result = await self.db.execute(
            select(
                month_bucket,
                Category.investment_flow_type,
                Account.is_retirement,
                Account.account_type,
                func.sum(flow_amount_expr()).label("amount"),
            )
            .join(Account, Transaction.account_id == Account.id)
            .outerjoin(Category, Transaction.category_id == Category.id)
            .where(
                and_(
                    Transaction.date >= month_start,
                    Transaction.date <= period_end,
                    Transaction.is_transfer == False,
                    Transaction.is_hidden == False,
                    Account.is_active == True,
                    retirement_filter_clause,
                    Category.investment_flow_type.in_(
                        [
                            Category.INVESTMENT_FLOW_CONTRIBUTION,
                            Category.INVESTMENT_FLOW_EMPLOYER_MATCH,
                        ]
                    ),
                )
            )
            .group_by(
                month_bucket,
                Category.investment_flow_type,
                Account.is_retirement,
                Account.account_type,
                Account.id,  # one row per account and month, floored below (C-4)
            )
        )

        monthly_map: dict[date, dict[str, Decimal]] = {
            month: {
                "retirement_contributions": Decimal("0"),
                "non_retirement_contributions": Decimal("0"),
                "employer_match": Decimal("0"),
                "hysa_savings": Decimal("0"),
            }
            for month in month_sequence
        }
        for month_value, flow_type, is_retirement, account_type, amount in monthly_rows_result:
            bucket_month = date(month_value.year, month_value.month, 1)
            if bucket_month in monthly_map:
                normalized_amount = floor0(amount)
                if flow_type == Category.INVESTMENT_FLOW_EMPLOYER_MATCH:
                    monthly_map[bucket_month]["employer_match"] += normalized_amount
                elif is_retirement:
                    # Retirement wins over savings everywhere (docs/metrics.md).
                    monthly_map[bucket_month]["retirement_contributions"] += normalized_amount
                elif account_type in {AccountType.SAVINGS, AccountType.SAVINGS.value}:
                    monthly_map[bucket_month]["hysa_savings"] += normalized_amount
                else:
                    monthly_map[bucket_month]["non_retirement_contributions"] += normalized_amount

        points = []
        for month in month_sequence:
            retirement_contributions = monthly_map[month]["retirement_contributions"]
            non_retirement_contributions = monthly_map[month]["non_retirement_contributions"]
            employer_match = monthly_map[month]["employer_match"]
            hysa_savings = monthly_map[month]["hysa_savings"]
            total = (
                retirement_contributions
                + non_retirement_contributions
                + employer_match
                + hysa_savings
            )
            points.append(
                {
                    "x": month.isoformat(),
                    "retirement_contributions": float(retirement_contributions),
                    "non_retirement_contributions": float(non_retirement_contributions),
                    "employer_match": float(employer_match),
                    "hysa_savings": float(hysa_savings),
                    "total": float(total),
                }
            )

        return {
            "points": points,
            "start": month_sequence[0],
            "end": month_sequence[-1],
        }

    async def get_account_flow_drilldown(
        self,
        account_id: str,
        window: str | None,
        flow: str,
    ) -> dict:
        try:
            account_uuid = uuid.UUID(account_id)
        except ValueError as exc:
            raise ValueError("Invalid account id") from exc

        flow_type = (flow or "").lower()
        if flow_type not in {"contribution", "withdrawal"}:
            raise ValueError("Invalid flow type")

        normalized_window = self._normalize_account_window(window)
        account_result = await self.db.execute(
            select(Account).where(Account.id == account_uuid)
        )
        account = account_result.scalar_one_or_none()
        if not account:
            raise LookupError("Account not found")

        period_start, period_end = await self._resolve_period_bounds(
            [account_uuid],
            normalized_window,
        )
        contribution_match, withdrawal_match = self._flow_match_clauses()
        flow_match = contribution_match if flow_type == "contribution" else withdrawal_match
        # The same window as the performance row this drills into.
        start_map, end_map = await self._snapshot_bounds([account_uuid], period_start, period_end)
        flow_after, flow_through = self._flow_window(
            start_map.get(str(account_uuid)), end_map.get(str(account_uuid)), period_start, period_end)

        txn_result = await self.db.execute(
            select(Transaction, Category.name.label("category_name"),
                   Category.investment_flow_type.label("investment_flow_type"))
            .outerjoin(Category, Transaction.category_id == Category.id)
            .where(
                and_(
                    Transaction.account_id == account_uuid,
                    Transaction.date > flow_after,
                    Transaction.date <= flow_through,
                    Transaction.is_transfer == False,
                    Transaction.is_hidden == False,
                    flow_match,
                )
            )
            .order_by(Transaction.date.desc(), Transaction.created_at.desc())
        )

        transactions = []
        total = Decimal("0")
        for txn, category_name, txn_flow in txn_result:
            normalized_amount = abs(txn.amount)
            # Same signed rule as the performance row this drills into (C-4).
            total += flow_amount(txn_flow, account.account_type, txn.amount)
            transactions.append(
                {
                    "id": str(txn.id),
                    "date": txn.date,
                    "description": txn.display_description,
                    "category_name": category_name or "Uncategorized",
                    "amount": normalized_amount,
                    "signed_amount": txn.amount,
                }
            )

        return {
            "account": account,
            "window": normalized_window,
            "flow": flow_type,
            "period_start": flow_after + timedelta(days=1),
            "period_end": flow_through,
            "count": len(transactions),
            "total": total,
            "transactions": transactions,
        }

    async def _build_account_performance_chart(
        self,
        account_summaries: list[dict],
        period_start: date,
        period_end: date,
    ) -> dict:
        if not account_summaries:
            return {"series": []}

        account_ids = [summary["id"] for summary in account_summaries]
        account_uuid_ids = [uuid.UUID(account_id) for account_id in account_ids]

        baseline_subq = (
            select(
                BalanceSnapshot.account_id,
                func.max(BalanceSnapshot.date).label("max_date"),
            )
            .where(
                and_(
                    BalanceSnapshot.account_id.in_(account_uuid_ids),
                    BalanceSnapshot.date <= period_start,
                )
            )
            .group_by(BalanceSnapshot.account_id)
            .subquery()
        )
        baseline_rows = await self.db.execute(
            select(
                BalanceSnapshot.account_id,
                BalanceSnapshot.balance,
                BalanceSnapshot.date,
            ).join(
                baseline_subq,
                and_(
                    BalanceSnapshot.account_id == baseline_subq.c.account_id,
                    BalanceSnapshot.date == baseline_subq.c.max_date,
                ),
            )
        )

        window_rows = await self.db.execute(
            select(
                BalanceSnapshot.account_id,
                BalanceSnapshot.balance,
                BalanceSnapshot.date,
            ).where(
                and_(
                    BalanceSnapshot.account_id.in_(account_uuid_ids),
                    BalanceSnapshot.date >= period_start,
                    BalanceSnapshot.date <= period_end,
                )
            )
        )

        points_by_account: dict[str, dict[date, Decimal]] = {account_id: {} for account_id in account_ids}
        for account_id, balance, _ in baseline_rows:
            points_by_account[str(account_id)][period_start] = balance or Decimal("0")
        for account_id, balance, snapshot_date in window_rows:
            points_by_account[str(account_id)][snapshot_date] = balance or Decimal("0")

        series = []
        for idx, summary in enumerate(account_summaries):
            account_id = summary["id"]
            account_points = points_by_account.get(account_id, {})
            if not account_points:
                continue
            sorted_points = sorted(account_points.items(), key=lambda item: item[0])
            series.append(
                {
                    "id": account_id,
                    "label": summary["name"],
                    "color": ACCOUNT_CHART_COLORS[idx % len(ACCOUNT_CHART_COLORS)],
                    "points": [
                        {"x": point_date.isoformat(), "y": float(value)}
                        for point_date, value in sorted_points
                    ],
                }
            )

        return {"series": series}

    async def _build_top_holding_performance_rows(self, holdings: list[dict], window: str) -> list[dict]:
        performance_candidates: dict[tuple[str, str], dict] = {}
        for holding in holdings:
            if holding["market_value"] is None:
                continue
            key = (holding["ticker"], holding["price_source"])
            if key not in performance_candidates:
                performance_candidates[key] = {
                    "ticker": holding["ticker"],
                    "name": holding["name"] or holding["ticker"],
                    "price_source": holding["price_source"],
                    "market_value": Decimal("0"),
                }
            performance_candidates[key]["market_value"] += holding["market_value"]

        top_candidates = sorted(
            performance_candidates.values(),
            key=lambda candidate: candidate["market_value"],
            reverse=True,
        )[:10]

        if not top_candidates:
            return []

        price_service = StockPriceService(self.db)
        tsp_history_cache = await price_service.get_tsp_history()
        perf_tasks = [
            price_service.get_holding_performance(
                candidate["ticker"],
                candidate["price_source"],
                window,
                tsp_history_cache=tsp_history_cache,
            )
            for candidate in top_candidates
        ]
        perfs = await asyncio.gather(*perf_tasks)

        return [{**candidate, "performance": perf} for candidate, perf in zip(top_candidates, perfs)]
