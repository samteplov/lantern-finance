"""Monthly Comparison and its drilldowns.

Part of CalculationService (app/services/calculations.py), ROADMAP ENG-9.
"""
import uuid
from calendar import monthrange
from datetime import date
from decimal import Decimal

from dateutil.relativedelta import relativedelta
from sqlalchemy import and_, func, or_, select

from app.models import Account, AccountType, Category, Transaction
from app.services.calc.filters import (
    counted_transaction,
    income_category,
    spending_category,
)
from app.services.calc.flows import (
    floor0,
    floored_flow_total,
    flow_amount,
    flow_amount_expr,
)
from app.services.category_rollup import category_and_children, roll_up
from app.timeutils import local_today


class ComparisonMixin:
    async def get_monthly_comparison(
        self,
        months: int = 12,
        respect_show_transactions: bool = True,
    ) -> dict:
        """Build month-over-month matrix for income, spending, and contributions.

        Uses the dashboard's rules (get_monthly_spending), so each month's Net
        matches it (ROADMAP P0-2, C-3):
        - Income/Spending follow each category's Income/Spending flags. The
          real-estate flags only choose the row: Rental Income is the rental
          part of Income, Rental Expense the rental part of Spending.
        - Spending includes uncategorized money out, like the dashboard.
        - Net subtracts only contributions paid from income (accounts without
          contributions_from_paycheck). The Contributions rows still show all
          contributions, grouped by destination.
        """
        months = max(3, min(months, 24))
        current_month_start = local_today().replace(day=1)
        month_sequence = [
            current_month_start - relativedelta(months=i)
            for i in range(months - 1, -1, -1)
        ]
        start_date = month_sequence[0]
        _, last_day = monthrange(current_month_start.year, current_month_start.month)
        end_date = date(current_month_start.year, current_month_start.month, last_day)

        account_visibility_condition = (
            Account.show_transactions == True if respect_show_transactions else True
        )

        income_rows = await self.db.execute(
            select(
                func.date_trunc("month", Transaction.date).label("month_bucket"),
                Category.id,
                Category.name,
                func.sum(Transaction.amount).label("total"),
            )
            .join(Account, Transaction.account_id == Account.id)
            .join(Category, Transaction.category_id == Category.id)
            .where(
                and_(
                    Transaction.date >= start_date,
                    Transaction.date <= end_date,
                    counted_transaction(),
                    Account.is_active == True,
                    account_visibility_condition,
                    income_category(rental=False),
                )
            )
            .group_by("month_bucket", Category.id, Category.name)
        )

        spending_rows = await self.db.execute(
            select(
                func.date_trunc("month", Transaction.date).label("month_bucket"),
                Category.id,
                Category.name,
                func.sum(Transaction.amount).label("net_total"),
            )
            .join(Account, Transaction.account_id == Account.id)
            .join(Category, Transaction.category_id == Category.id)
            .where(
                and_(
                    Transaction.date >= start_date,
                    Transaction.date <= end_date,
                    counted_transaction(),
                    Account.is_active == True,
                    account_visibility_condition,
                    spending_category(rental=False),
                )
            )
            .group_by("month_bucket", Category.id, Category.name)
        )

        # Uncategorized money out counts as spending, as on the dashboard
        # (credits without a category count nowhere).
        uncategorized_rows = await self.db.execute(
            select(
                func.date_trunc("month", Transaction.date).label("month_bucket"),
                func.sum(Transaction.amount).label("net_total"),
            )
            .join(Account, Transaction.account_id == Account.id)
            .where(
                and_(
                    Transaction.date >= start_date,
                    Transaction.date <= end_date,
                    Transaction.amount < 0,
                    Transaction.category_id.is_(None),
                    counted_transaction(),
                    Account.is_active == True,
                    account_visibility_condition,
                )
            )
            .group_by("month_bucket")
        )

        rental_income_rows = await self.db.execute(
            select(
                func.date_trunc("month", Transaction.date).label("month_bucket"),
                Category.id,
                Category.name,
                func.sum(Transaction.amount).label("total"),
            )
            .join(Account, Transaction.account_id == Account.id)
            .join(Category, Transaction.category_id == Category.id)
            .where(
                and_(
                    Transaction.date >= start_date,
                    Transaction.date <= end_date,
                    counted_transaction(),
                    Account.is_active == True,
                    account_visibility_condition,
                    income_category(rental=True),
                )
            )
            .group_by("month_bucket", Category.id, Category.name)
        )

        rental_expense_rows = await self.db.execute(
            select(
                func.date_trunc("month", Transaction.date).label("month_bucket"),
                Category.id,
                Category.name,
                func.sum(Transaction.amount).label("net_total"),
            )
            .join(Account, Transaction.account_id == Account.id)
            .join(Category, Transaction.category_id == Category.id)
            .where(
                and_(
                    Transaction.date >= start_date,
                    Transaction.date <= end_date,
                    counted_transaction(),
                    Account.is_active == True,
                    account_visibility_condition,
                    spending_category(rental=True),
                )
            )
            .group_by("month_bucket", Category.id, Category.name)
        )

        contribution_rows = await self.db.execute(
            select(
                func.date_trunc("month", Transaction.date).label("month_bucket"),
                Category.investment_flow_type,
                Account.is_retirement,
                Account.account_type,
                Account.contributions_from_paycheck,
                func.sum(flow_amount_expr()).label("total"),
            )
            .join(Account, Transaction.account_id == Account.id)
            .join(Category, Transaction.category_id == Category.id)
            .where(
                and_(
                    Transaction.date >= start_date,
                    Transaction.date <= end_date,
                    counted_transaction(),
                    Account.is_active == True,
                    Category.investment_flow_type.in_(
                        [
                            Category.INVESTMENT_FLOW_CONTRIBUTION,
                            Category.INVESTMENT_FLOW_EMPLOYER_MATCH,
                        ]
                    ),
                )
            )
            .group_by(
                "month_bucket",
                Category.investment_flow_type,
                Account.is_retirement,
                Account.account_type,
                Account.contributions_from_paycheck,
                Account.id,  # one row per account and month, floored below (C-4)
            )
        )

        month_keys = [(m.year, m.month) for m in month_sequence]
        month_labels = [m.strftime("%b %Y") for m in month_sequence]

        def _row_stats(values: list[Decimal]) -> dict:
            """Total over every month shown; Avg and MoM Delta over completed
            months only (C-14). The last month is the current, unfinished one,
            which made early-month deltas look like big drops."""
            completed = values[:-1]
            return {
                "total": sum(values, Decimal("0")),
                "avg": (sum(completed, Decimal("0")) / Decimal(len(completed))) if completed else Decimal("0"),
                "delta": (completed[-1] - completed[-2]) if len(completed) >= 2 else Decimal("0"),
            }

        tree = await self._category_tree()

        def _build_section(rows, value_fn, skip_empty=False):
            series_map: dict[str, dict] = {}
            for month_bucket, category_id, category_name, raw_total in rows:
                key = str(category_id)
                if key not in series_map:
                    series_map[key] = {
                        "category_id": key,
                        "category_name": category_name,
                        "values": {(y, mo): Decimal("0") for y, mo in month_keys},
                    }
                month_key = (month_bucket.year, month_bucket.month)
                if month_key in series_map[key]["values"]:
                    series_map[key]["values"][month_key] = value_fn(raw_total or Decimal("0"))
            built_rows = []
            for row in series_map.values():
                values = [row["values"][key] for key in month_keys]
                built_rows.append(
                    {
                        "category_id": row["category_id"],
                        "category_name": row["category_name"],
                        "values": values,
                        **_row_stats(values),
                    }
                )
            if skip_empty:
                # An income category whose only rows were corrections nets to 0
                # every month (C-19); don't list it, as Reports doesn't.
                built_rows = [r for r in built_rows if any(r["values"])]
            # C-18: subcategories add into their parent month by month, each
            # already netted and floored, so the section totals don't move.
            built_rows = roll_up(built_rows, tree, id_key="category_id", name_key="category_name",
                                 color_key=None, sum_keys=("values",))
            for row in built_rows:
                if "children" in row:
                    row.update(_row_stats(row["values"]))
            built_rows.sort(key=lambda item: item["total"], reverse=True)
            return built_rows

        # Income nets corrections against money in, floored at 0 (C-19).
        income_category_rows = _build_section(
            income_rows, lambda v: v if v > 0 else Decimal("0"), skip_empty=True
        )
        spending_category_rows = _build_section(
            [*spending_rows,
             *((bucket, "uncategorized", "Uncategorized", total) for bucket, total in uncategorized_rows)],
            lambda v: abs(v) if v < 0 else Decimal("0"),
        )
        rental_income_category_rows = _build_section(
            rental_income_rows, lambda v: v if v > 0 else Decimal("0"), skip_empty=True
        )
        rental_expense_category_rows = _build_section(
            rental_expense_rows,
            lambda v: abs(v) if v < 0 else Decimal("0"),
        )
        contribution_bucket_values: dict[str, dict[tuple[int, int], Decimal]] = {
            "retirement": {(y, mo): Decimal("0") for y, mo in month_keys},
            "non_retirement": {(y, mo): Decimal("0") for y, mo in month_keys},
            "hysa": {(y, mo): Decimal("0") for y, mo in month_keys},
            "employer_match": {(y, mo): Decimal("0") for y, mo in month_keys},
        }
        # Contributions paid from income: what Net subtracts.
        income_funded_contributions = {(y, mo): Decimal("0") for y, mo in month_keys}
        for month_bucket, flow_type, is_retirement, account_type, from_paycheck, total in contribution_rows:
            month_key = (month_bucket.year, month_bucket.month)
            if month_key not in contribution_bucket_values["retirement"]:
                continue
            amount = floor0(total)
            if flow_type == Category.INVESTMENT_FLOW_EMPLOYER_MATCH:
                contribution_bucket_values["employer_match"][month_key] += amount
                continue
            if not from_paycheck:
                income_funded_contributions[month_key] += amount
            is_savings_account = account_type in {
                AccountType.SAVINGS,
                AccountType.SAVINGS.value,
            }
            # Retirement wins over savings everywhere (docs/metrics.md).
            if is_retirement:
                contribution_bucket_values["retirement"][month_key] += amount
            elif is_savings_account:
                contribution_bucket_values["hysa"][month_key] += amount
            else:
                contribution_bucket_values["non_retirement"][month_key] += amount

        def _build_bucket_row(bucket_key: str, label: str) -> dict:
            values = [contribution_bucket_values[bucket_key][key] for key in month_keys]
            return {
                "bucket": bucket_key,
                "category_id": None,
                "category_name": label,
                "values": values,
                **_row_stats(values),
            }

        contribution_category_rows = [
            _build_bucket_row("retirement", "Retirement Contributions"),
            _build_bucket_row("non_retirement", "Non-Retirement Contributions"),
            _build_bucket_row("hysa", "HYSA Savings"),
            _build_bucket_row("employer_match", "Employer Match"),
        ]

        def _summary_values(category_rows):
            values = [Decimal("0") for _ in month_keys]
            for row in category_rows:
                for idx, value in enumerate(row["values"]):
                    values[idx] += value
            return values

        income_values = _summary_values(income_category_rows)
        spending_values = _summary_values(spending_category_rows)
        rental_income_values = _summary_values(rental_income_category_rows)
        rental_expense_values = _summary_values(rental_expense_category_rows)
        personal_contribution_values = [
            contribution_bucket_values["retirement"][key]
            + contribution_bucket_values["non_retirement"][key]
            + contribution_bucket_values["hysa"][key]
            for key in month_keys
        ]
        employer_contribution_values = [
            contribution_bucket_values["employer_match"][key]
            for key in month_keys
        ]
        net_values = [
            income_values[i]
            + rental_income_values[i]
            - spending_values[i]
            - rental_expense_values[i]
            - income_funded_contributions[key]
            for i, key in enumerate(month_keys)
        ]

        def _summary_row(
            key: str,
            label: str,
            values: list[Decimal],
            drilldown_section: str | None = None,
            drilldown_bucket: str | None = None,
        ) -> dict:
            return {
                "key": key,
                "label": label,
                "values": values,
                **_row_stats(values),
                "drilldown_section": drilldown_section,
                "drilldown_bucket": drilldown_bucket,
            }

        return {
            "months": [
                {"year": m.year, "month": m.month, "label": month_labels[idx],
                 # The last month is still in progress (C-14).
                 "is_current": idx == len(month_sequence) - 1}
                for idx, m in enumerate(month_sequence)
            ],
            "summary_rows": [
                _summary_row("income", "Income", income_values, drilldown_section="income"),
                _summary_row(
                    "rental_income",
                    "Rental Income",
                    rental_income_values,
                    drilldown_section="rental_income",
                ),
                _summary_row("spending", "Spending", spending_values, drilldown_section="spending"),
                _summary_row(
                    "rental_expense",
                    "Rental Expense",
                    rental_expense_values,
                    drilldown_section="rental_expense",
                ),
                _summary_row(
                    "contributions",
                    "Contributions (Personal)",
                    personal_contribution_values,
                    drilldown_section="contributions",
                    drilldown_bucket="personal",
                ),
                _summary_row(
                    "employer_contributions",
                    "Employer Contributions",
                    employer_contribution_values,
                    drilldown_section="contributions",
                    drilldown_bucket="employer_match",
                ),
                _summary_row("net", "Net", net_values),
            ],
            "sections": [
                {
                    "key": "income",
                    "label": "Income Categories",
                    "rows": income_category_rows,
                },
                {
                    "key": "rental_income",
                    "label": "Rental Income Categories",
                    "rows": rental_income_category_rows,
                },
                {
                    "key": "contributions",
                    "label": "Contribution Categories",
                    "rows": contribution_category_rows,
                },
                {
                    "key": "spending",
                    "label": "Spending Categories",
                    "rows": spending_category_rows,
                },
                {
                    "key": "rental_expense",
                    "label": "Rental Expense Categories",
                    "rows": rental_expense_category_rows,
                },
            ],
        }

    async def get_monthly_comparison_drilldown(
        self,
        year: int,
        month: int,
        section: str,
        category_id: str | None = None,
        bucket: str | None = None,
        respect_show_transactions: bool = True,
    ) -> dict:
        start_date = date(year, month, 1)
        _, last_day = monthrange(year, month)
        end_date = date(year, month, last_day)
        account_visibility_condition = (
            Account.show_transactions == True if respect_show_transactions else True
        )

        normalized_section = (section or "").strip().lower()
        if normalized_section not in {
            "income",
            "spending",
            "contributions",
            "rental_income",
            "rental_expense",
        }:
            raise ValueError("Invalid section")

        # Same rules as get_monthly_comparison (P0-2, C-3): Income/Spending
        # flags decide what counts; the real-estate flags choose the row.
        if normalized_section == "income":
            category_filter = and_(
                income_category(rental=False),
            )
            amount_filter = True  # corrections net against income (C-19)
        elif normalized_section == "spending":
            category_filter = or_(
                and_(
                    spending_category(rental=False),
                ),
                and_(Transaction.category_id.is_(None), Transaction.amount < 0),
            )
            amount_filter = True
        elif normalized_section == "rental_income":
            category_filter = and_(
                income_category(rental=True),
            )
            amount_filter = True
        elif normalized_section == "rental_expense":
            category_filter = and_(
                spending_category(rental=True),
            )
            amount_filter = True
        else:
            normalized_bucket = (bucket or "").strip().lower()
            if normalized_bucket == "retirement":
                category_filter = and_(
                    Category.investment_flow_type == Category.INVESTMENT_FLOW_CONTRIBUTION,
                    Account.is_retirement == True,
                )
            elif normalized_bucket == "non_retirement":
                category_filter = and_(
                    Category.investment_flow_type == Category.INVESTMENT_FLOW_CONTRIBUTION,
                    or_(Account.is_retirement == False, Account.is_retirement.is_(None)),
                    Account.account_type != AccountType.SAVINGS,
                )
            elif normalized_bucket == "hysa":
                category_filter = and_(
                    Category.investment_flow_type == Category.INVESTMENT_FLOW_CONTRIBUTION,
                    or_(Account.is_retirement == False, Account.is_retirement.is_(None)),
                    Account.account_type == AccountType.SAVINGS,
                )
            elif normalized_bucket == "personal":
                # The Contributions (Personal) row: every bucket but employer match.
                category_filter = (
                    Category.investment_flow_type == Category.INVESTMENT_FLOW_CONTRIBUTION
                )
            elif normalized_bucket == "employer_match":
                category_filter = (
                    Category.investment_flow_type == Category.INVESTMENT_FLOW_EMPLOYER_MATCH
                )
            else:
                category_filter = Category.investment_flow_type.in_(
                    [
                        Category.INVESTMENT_FLOW_CONTRIBUTION,
                        Category.INVESTMENT_FLOW_EMPLOYER_MATCH,
                    ]
                )
            amount_filter = True

        parsed_category_id = None
        uncategorized_only = (category_id or "").strip().lower() == "uncategorized"
        if category_id and not uncategorized_only:
            try:
                parsed_category_id = uuid.UUID(category_id)
            except ValueError:
                parsed_category_id = None

        query = (
            select(
                Transaction.id,
                Transaction.date,
                Transaction.amount,
                Transaction.description,
                Transaction.clean_description,
                Account.name.label("account_name"),
                Account.id.label("account_id"),
                Account.account_type,
                Transaction.category_id,
                Category.name.label("category_name"),
                Category.investment_flow_type.label("investment_flow_type"),
            )
            .join(Account, Transaction.account_id == Account.id)
            .outerjoin(Category, Transaction.category_id == Category.id)
            .where(
                and_(
                    Transaction.date >= start_date,
                    Transaction.date <= end_date,
                    amount_filter,
                    counted_transaction(),
                    Account.is_active == True,
                    account_visibility_condition if normalized_section != "contributions" else True,
                    category_filter,
                )
            )
            .order_by(Transaction.date.desc(), Transaction.created_at.desc())
        )
        if parsed_category_id:
            # C-18: a parent's row includes its subcategories.
            query = query.where(category_and_children(parsed_category_id))
        elif uncategorized_only:
            # The Uncategorized spending row (only the spending section has one).
            query = query.where(Transaction.category_id.is_(None))

        result = await self.db.execute(query)
        transactions = []
        total = Decimal("0")
        spending_rows = []
        flow_units = []
        for row in result:
            if normalized_section in {"spending", "rental_expense"}:
                # UI-46: as in the dashboard drilldown, a purchase is negative
                # (red) and a refund positive (green "+"). Display only.
                signed_amount = row.amount
                display_amount = abs(row.amount)
            elif normalized_section == "contributions":
                # C-4: a reversal on a savings/investment account is negative.
                signed_amount = flow_amount(row.investment_flow_type, row.account_type, row.amount)
                display_amount = abs(row.amount)
                flow_units.append(((row.account_id, row.investment_flow_type), signed_amount))
            else:
                signed_amount = row.amount
                display_amount = abs(row.amount)
            if normalized_section in {"spending", "rental_expense", "income", "rental_income"}:
                spending_rows.append((row.category_id, row.amount))
            elif normalized_section != "contributions":
                total += signed_amount
            transactions.append(
                {
                    "id": str(row.id),
                    "date": row.date,
                    "amount": display_amount,
                    "signed_amount": signed_amount,
                    "description": row.clean_description or row.description,
                    "account_name": row.account_name,
                    "category_name": row.category_name or "Uncategorized",
                }
            )

        if normalized_section in {"spending", "rental_expense"}:
            total = self.spending_total(spending_rows)
        elif normalized_section in {"income", "rental_income"}:
            total = self.income_total(spending_rows)
        elif normalized_section == "contributions":
            total = floored_flow_total(flow_units)
        adjustment = (
            total - sum((t["signed_amount"] for t in transactions), Decimal("0"))
            if normalized_section == "contributions" else Decimal("0")
        )

        return {
            "section": normalized_section,
            "year": year,
            "month": month,
            "total": total,
            "count": len(transactions),
            "transactions": transactions,
            "category_id": category_id,
            "bucket": bucket,
            "adjustment": adjustment,
        }

    async def get_monthly_metric_transactions(
        self,
        year: int,
        month: int,
        metric: str,
        respect_show_transactions: bool = False,
    ) -> dict:
        """Get transactions included in monthly income/spending report totals."""
        start_date = date(year, month, 1)
        _, last_day = monthrange(year, month)
        end_date = date(year, month, last_day)
        account_visibility_condition = (
            Account.show_transactions == True if respect_show_transactions else True
        )

        normalized_metric = metric.strip().lower()
        if normalized_metric not in {
            "income",
            "spending",
            "savings_investments",
            "investment_flows",
            "investment_contributions",
        }:
            raise ValueError(f"Unsupported metric '{metric}'")

        metric_account_visibility_condition = account_visibility_condition
        if normalized_metric in {
            "savings_investments",
            "investment_flows",
            "investment_contributions",
        }:
            # Investment flow drilldowns should include all active accounts,
            # even if an account is hidden from the main transactions page.
            metric_account_visibility_condition = True

        amount_condition = True  # income: corrections net against money in (C-19)
        category_condition = and_(
            income_category(),
        )
        transfer_condition = Transaction.is_transfer == False
        if normalized_metric == "spending":
            amount_condition = True
            category_condition = or_(
                spending_category(),
                and_(Transaction.category_id.is_(None), Transaction.amount < 0),
            )
        elif normalized_metric == "savings_investments":
            amount_condition = True
            category_condition = Category.investment_flow_type.in_(
                [
                    Category.INVESTMENT_FLOW_CONTRIBUTION,
                    Category.INVESTMENT_FLOW_EMPLOYER_MATCH,
                    Category.INVESTMENT_FLOW_WITHDRAWAL,
                ]
            )
            transfer_condition = Transaction.is_transfer == False
        elif normalized_metric == "investment_flows":
            amount_condition = True
            category_condition = Category.investment_flow_type.in_(
                [
                    Category.INVESTMENT_FLOW_CONTRIBUTION,
                    Category.INVESTMENT_FLOW_EMPLOYER_MATCH,
                    Category.INVESTMENT_FLOW_WITHDRAWAL,
                ]
            )
            transfer_condition = Transaction.is_transfer == False
        elif normalized_metric == "investment_contributions":
            amount_condition = True
            category_condition = Category.investment_flow_type.in_(
                [
                    Category.INVESTMENT_FLOW_CONTRIBUTION,
                    Category.INVESTMENT_FLOW_EMPLOYER_MATCH,
                ]
            )
            transfer_condition = Transaction.is_transfer == False

        result = await self.db.execute(
            select(
                Transaction.id,
                Transaction.date,
                Transaction.amount,
                Transaction.description,
                Transaction.clean_description,
                Account.name.label("account_name"),
                Account.id.label("account_id"),
                Account.account_type,
                Transaction.category_id,
                Category.name.label("category_name"),
                Category.investment_flow_type.label("investment_flow_type"),
            )
            .join(Account, Transaction.account_id == Account.id)
            .outerjoin(Category, Transaction.category_id == Category.id)
            .where(
                and_(
                    Transaction.date >= start_date,
                    Transaction.date <= end_date,
                    amount_condition,
                    transfer_condition,
                    Transaction.is_hidden == False,
                    Account.is_active == True,
                    metric_account_visibility_condition,
                    category_condition,
                )
            )
            .order_by(Transaction.date.desc(), Transaction.created_at.desc())
        )

        transactions = []
        total = Decimal("0")
        spending_rows = []
        flow_units = []
        withdrawal_units = []
        for row in result:
            signed_amount = row.amount
            if normalized_metric in {
                "investment_flows",
                "investment_contributions",
                "savings_investments",
            }:
                flow_type = row.investment_flow_type or Category.INVESTMENT_FLOW_NONE
                # C-4: by direction on savings/investment accounts, so a
                # reversal shows (and counts) with the opposite sign.
                amount = flow_amount(flow_type, row.account_type, row.amount)
                if flow_type in {
                    Category.INVESTMENT_FLOW_CONTRIBUTION,
                    Category.INVESTMENT_FLOW_EMPLOYER_MATCH,
                }:
                    signed_amount = amount
                    flow_units.append(((row.account_id, flow_type), amount))
                elif flow_type == Category.INVESTMENT_FLOW_WITHDRAWAL:
                    signed_amount = -amount
                    withdrawal_units.append(((row.account_id, flow_type), amount))

            display_amount = abs(signed_amount)
            transactions.append(
                {
                    "id": str(row.id),
                    "date": row.date,
                    "amount": display_amount,
                    "signed_amount": signed_amount,
                    "description": row.clean_description or row.description,
                    "account_name": row.account_name,
                    "category_name": row.category_name or "Uncategorized",
                    "investment_flow_type": row.investment_flow_type or Category.INVESTMENT_FLOW_NONE,
                }
            )
            if normalized_metric == "income":
                spending_rows.append((row.category_id, row.amount))
            elif normalized_metric in {
                "investment_flows",
                "investment_contributions",
                "savings_investments",
            }:
                pass  # totalled below from floored units (C-4)
            else:
                spending_rows.append((row.category_id, row.amount))

        if normalized_metric == "spending":
            total = self.spending_total(spending_rows)
        elif normalized_metric == "income":
            total = self.income_total(spending_rows)
        else:
            total = floored_flow_total(flow_units) - floored_flow_total(withdrawal_units)
        # Flows: what the per-account floor (C-4) adds on top of the listed rows.
        adjustment = (
            total - sum((t["signed_amount"] for t in transactions), Decimal("0"))
            if normalized_metric in {"investment_flows", "investment_contributions", "savings_investments"}
            else Decimal("0")
        )

        return {
            "metric": normalized_metric,
            "year": year,
            "month": month,
            "start_date": start_date,
            "end_date": end_date,
            "total": total,
            "count": len(transactions),
            "transactions": transactions,
            "adjustment": adjustment,
        }
