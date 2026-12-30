"""Calendar-year reporting using the same inclusion rules as monthly reports."""
from datetime import date
from calendar import monthrange
from types import SimpleNamespace
from decimal import Decimal

from sqlalchemy import and_, case, extract, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.services.category_rollup import CategoryTree, category_and_children, roll_up
from app.models import Account, Category, Transaction
from app.services.calculations import DIRECTIONAL_ACCOUNT_TYPE_VALUES, CalculationService, flow_amount
from app.timeutils import local_today

ZERO = Decimal("0")
UNCATEGORIZED_COLOR = "#9CA3AF"
ASSET_GROUPS = {"retirement": "Retirement", "cash": "Cash", "stocks": "Brokerage / stocks",
                "bonds": "Bonds", "real_estate": "Real estate", "crypto": "Crypto",
                "commodities": "Commodities", "mixed": "Mixed assets", "other": "Other"}


class AnnualReportService:
    def __init__(self, db: AsyncSession):
        self.db = db

    async def available_years(self, today: date) -> list[int]:
        result = await self.db.execute(
            select(extract("year", Transaction.date).label("year"))
            .join(Account, Transaction.account_id == Account.id)
            .where(Transaction.date <= today, Transaction.is_hidden == False,
                   Transaction.is_transfer == False, Account.is_active == True)
            .distinct()
        )
        return sorted({today.year, *(int(row.year) for row in result)}, reverse=True)

    async def get_report(self, year: int, today: date | None = None) -> dict:
        today = today or local_today()
        if not 1 <= year <= today.year:
            raise ValueError("Select the current year or a past year")
        start = date(year, 1, 1)
        end = min(today, date(year, 12, 31))
        # Aggregate in SQL to avoid loading an entire year of transaction objects.
        dimensions = [
            extract("month", Transaction.date).label("month"),
            Account.id.label("account_id"), Account.name.label("account_name"),
            Account.institution, Account.is_retirement, Account.contributions_from_paycheck,
            Account.show_transactions,
            Account.asset_class, Account.account_type,
            Category.id.label("category_id"), Category.name.label("category_name"),
            Category.color.label("category_color"), Category.include_in_income, Category.include_in_spending,
            Category.investment_flow_type,
        ]
        result = await self.db.execute(
            select(*dimensions,
                   func.sum(Transaction.amount).label("signed"),
                   func.sum(case((Transaction.amount > 0, Transaction.amount), else_=ZERO)).label("credits"),
                   func.sum(case((Transaction.amount < 0, -Transaction.amount), else_=ZERO)).label("debits"),
                   func.count(Transaction.id).label("transaction_count"))
            .join(Account, Transaction.account_id == Account.id)
            .outerjoin(Category, Transaction.category_id == Category.id)
            .where(Transaction.date >= start, Transaction.date <= end,
                   Transaction.is_hidden == False, Transaction.is_transfer == False,
                   Account.is_active == True)
            .group_by(*dimensions)
        )
        report = self.summarize(result, end.month)
        # C-18: subcategories add into their parent, after each was netted per month.
        tree = await CategoryTree.load(self.db)
        if tree.has_children():
            for key in ("categories", "income_sources"):
                report[key] = sorted(roll_up(report[key], tree), key=lambda c: c["amount"], reverse=True)
        return {**report, "year": year, "start": start, "end": end,
                "is_ytd": year == today.year,
                "cash_flow_sankey": self.cash_flow_sankey(report)}

    @staticmethod
    def summarize(rows, month_count: int) -> dict:
        categories, income, accounts = {}, {}, {}
        months = [{"label": date(2000, m, 1).strftime("%b"), "income": ZERO,
                   "spending": ZERO, "contribution": ZERO, "employer_match": ZERO,
                   "withdrawal": ZERO, "category_totals": {}, "income_totals": {}}
                  for m in range(1, month_count + 1)]
        count = 0
        flow_units = {}
        for row in rows:
            count += row.transaction_count
            month = months[int(row.month) - 1]
            key = str(row.category_id) if row.category_id else "uncategorized"
            name = row.category_name or "Uncategorized"
            # Drilldown rows and older callers don't carry a color.
            color = getattr(row, "category_color", None) or (
                "#6B7280" if row.category_id else UNCATEGORIZED_COLOR)
            if row.show_transactions:
                if row.include_in_spending or row.category_id is None:
                    amount = -row.signed if row.category_id else row.debits
                    categories.setdefault(key, {"id": key, "name": name, "color": color, "amount": ZERO})
                    month["category_totals"][key] = month["category_totals"].get(key, ZERO) + amount
                if row.include_in_income and not row.include_in_spending:
                    # Money in minus corrections/reversals (C-19); floored per month below.
                    income.setdefault(key, {"id": key, "name": name, "color": color, "amount": ZERO})
                    month["income_totals"][key] = month["income_totals"].get(key, ZERO) + row.signed
            flow = row.investment_flow_type
            if flow in {"contribution", "employer_match", "withdrawal"}:
                account = accounts.setdefault(str(row.account_id), {
                    "id": str(row.account_id), "name": row.account_name,
                    "institution": row.institution, "is_retirement": row.is_retirement,
                    # Rows from before the setting existed: retirement meant paycheck-funded.
                    "contributions_from_paycheck": getattr(row, "contributions_from_paycheck", row.is_retirement),
                    "asset_group": AnnualReportService.asset_group(row),
                    "account_type": getattr(row.account_type, "value", row.account_type),
                    "contribution": ZERO, "employer_match": ZERO, "withdrawal": ZERO,
                })
                # C-4: by direction on savings/investment accounts (a reversal
                # nets out), sign-blind elsewhere; floored per account, month
                # and flow once every row is in.
                account_type = getattr(row.account_type, "value", row.account_type)
                if account_type in DIRECTIONAL_ACCOUNT_TYPE_VALUES:
                    amount = -row.signed if flow == "withdrawal" else row.signed
                else:
                    amount = row.credits + row.debits
                unit = (str(row.account_id), int(row.month), flow)
                flow_units[unit] = flow_units.get(unit, ZERO) + amount
        # Each category is netted and floored at 0 per month, as on the dashboard,
        # and the year is the sum of its months, so the monthly rows add up to the
        # annual totals (C-15). A refund in a later month than its purchase no
        # longer lowers the year.
        for category in categories.values():
            category["amount"] = ZERO
        for month in months:
            month["spending"] = ZERO
            for key, value in month.pop("category_totals").items():
                floored = max(ZERO, value)
                categories[key]["amount"] += floored
                month["spending"] += floored
            for key, value in month.pop("income_totals").items():
                floored = max(ZERO, value)
                income[key]["amount"] += floored
                month["income"] += floored
        for (account_id, month_number, flow), amount in flow_units.items():
            floored = max(ZERO, amount)
            accounts[account_id][flow] += floored
            months[month_number - 1][flow] += floored
        # An account whose flows were all reversed nets to 0: don't list it (C-4).
        accounts = {key: a for key, a in accounts.items()
                    if a["contribution"] or a["employer_match"] or a["withdrawal"]}
        for account in accounts.values():
            account["net"] = account["contribution"] + account["employer_match"] - account["withdrawal"]
        asset_groups = {}
        for account in accounts.values():
            key = account["asset_group"]
            group = asset_groups.setdefault(key, {"id": key, "name": ASSET_GROUPS[key],
                "contribution": ZERO, "employer_match": ZERO, "withdrawal": ZERO, "net": ZERO})
            for flow in ("contribution", "employer_match", "withdrawal", "net"):
                group[flow] += account[flow]
        total_income = sum((source["amount"] for source in income.values()), ZERO)
        total_spending = sum((category["amount"] for category in categories.values()), ZERO)
        totals = {flow: sum((account[flow] for account in accounts.values()), ZERO)
                  for flow in ("contribution", "employer_match", "withdrawal", "net")}
        return {"categories": sorted((c for c in categories.values() if c["amount"]), key=lambda c: c["amount"], reverse=True),
                "income_sources": sorted((c for c in income.values() if c["amount"]), key=lambda c: c["amount"], reverse=True),
                "accounts": sorted(accounts.values(), key=lambda a: a["contribution"], reverse=True),
                "asset_groups": list(asset_groups.values()),
                "months": months, "total_income": total_income, "total_spending": total_spending,
                "income_less_spending": total_income - total_spending, "flows": totals, "count": count}

    @staticmethod
    def contribution_breakdown(accounts) -> dict:
        """Split the year's contributions into the cash-flow Sankey buckets.

        Same rules as CalculationService.get_monthly_contribution_breakdown:
        match -> employer_match; retirement account -> retirement; savings
        account -> hysa; anything else -> brokerage. Withdrawals are left out.
        payroll_funded: contributions to accounts with contributions_from_paycheck.
        """
        buckets = {"retirement": ZERO, "employer_match": ZERO, "brokerage": ZERO, "hysa": ZERO,
                   "payroll_funded": ZERO}
        for account in accounts:
            buckets["employer_match"] += account["employer_match"]
            if account.get("contributions_from_paycheck", account["is_retirement"]):
                buckets["payroll_funded"] += account["contribution"]
            if account["is_retirement"]:
                buckets["retirement"] += account["contribution"]
            elif account.get("account_type") == "savings":
                buckets["hysa"] += account["contribution"]
            else:
                buckets["brokerage"] += account["contribution"]
        return buckets

    @staticmethod
    def cash_flow_sankey(report: dict) -> dict:
        """Sankey data for the year, reusing the monthly Reports builder.

        Income and Spending are the annual report's own totals. As on the
        monthly page, contributions paid from income (brokerage, HYSA, an IRA
        funded from checking) come out of Income, and paycheck-deducted
        contributions and employer match enter as payroll-funded.
        """
        breakdown = AnnualReportService.contribution_breakdown(report["accounts"])
        totals = {
            "total_income": report["total_income"],
            "total_spending": report["total_spending"],
            "non_retirement_contributions": (breakdown["retirement"] + breakdown["brokerage"]
                                             + breakdown["hysa"] - breakdown["payroll_funded"]),
            "categories": report["categories"],
        }
        return CalculationService.build_cash_flow_sankey(totals, report["income_sources"], breakdown)

    @staticmethod
    def asset_group(account) -> str:
        if account.is_retirement:
            return "retirement"
        asset = getattr(account.asset_class, "value", account.asset_class)
        account_type = getattr(account.account_type, "value", account.account_type)
        if account_type in {"checking", "savings"}:
            return "cash"
        if asset in ASSET_GROUPS and asset != "other":
            return asset
        if account_type == "investment":
            return "stocks"
        return "other"

    @staticmethod
    def _metric_filter(metric):
        """SQL for the rows `metric` can count (a superset is fine; never fewer)."""
        flows = ["contribution", "employer_match", "withdrawal"]
        spending = and_(Account.show_transactions == True, or_(  # noqa: E712
            Category.include_in_spending == True,  # noqa: E712
            and_(Transaction.category_id.is_(None), Transaction.amount < 0)))
        income = and_(Account.show_transactions == True, Category.include_in_income == True,  # noqa: E712
                      Category.include_in_spending == False)  # noqa: E712
        return {
            "spending": spending,
            "income": income,
            "income_less_spending": or_(spending, income),
            "net": Category.investment_flow_type.in_(flows),
            **{flow: Category.investment_flow_type == flow for flow in flows},
        }.get(metric)

    async def get_drilldown(self, year, metric, month=None, category_id=None,
                            account_id=None, asset_group=None, today=None):
        today = today or local_today()
        if not 1 <= year <= today.year:
            raise ValueError("Select the current year or a past year")
        start = date(year, month or 1, 1)
        end = min(today, date(year, month, monthrange(year, month)[1]) if month else date(year, 12, 31))
        query = (select(Transaction, Account, Category)
                 .join(Account, Transaction.account_id == Account.id)
                 .outerjoin(Category, Transaction.category_id == Category.id)
                 .where(Transaction.date >= start, Transaction.date <= end,
                        Transaction.is_hidden == False, Transaction.is_transfer == False,
                        Account.is_active == True)
                 .order_by(Transaction.date.desc(), Transaction.id))
        if account_id:
            query = query.where(Account.id == account_id)
        # PERF-5: narrow the year in SQL to the metric's rows; the Python check
        # below stays the definition, so what's kept can't change.
        metric_filter = self._metric_filter(metric)
        if metric_filter is not None:
            query = query.where(metric_filter)
        if category_id == "uncategorized":
            query = query.where(Transaction.category_id.is_(None))
        elif category_id:
            # C-18: a parent's row includes its subcategories.
            query = query.where(category_and_children(category_id))
        result = await self.db.execute(query)
        rows, transactions = [], []
        for txn, account, category in result:
            if asset_group and self.asset_group(account) != asset_group:
                continue
            spending = account.show_transactions and (
                category.include_in_spending if category else txn.amount < 0)
            income = (account.show_transactions and category and category.include_in_income
                      and not category.include_in_spending)
            flow = category.investment_flow_type if category else "none"
            relevant = ((metric == "income" and income) or (metric == "spending" and spending)
                        or (metric == "income_less_spending" and (income or spending))
                        or (metric == flow and flow in {"contribution", "employer_match", "withdrawal"})
                        or (metric == "net" and flow in {"contribution", "employer_match", "withdrawal"}))
            if not relevant:
                continue
            rows.append(SimpleNamespace(
                month=txn.date.month, account_id=account.id, account_name=account.name,
                institution=account.institution, is_retirement=account.is_retirement,
                contributions_from_paycheck=getattr(account, "contributions_from_paycheck", account.is_retirement),
                show_transactions=account.show_transactions, asset_class=account.asset_class,
                account_type=account.account_type, category_id=txn.category_id,
                category_name=category.name if category else None,
                include_in_income=category.include_in_income if category else False,
                include_in_spending=category.include_in_spending if category else False,
                investment_flow_type=flow, signed=txn.amount,
                credits=max(ZERO, txn.amount), debits=max(ZERO, -txn.amount), transaction_count=1))
            effect = txn.amount
            if metric == "spending":
                effect = -txn.amount
            elif metric in {"contribution", "employer_match", "withdrawal", "net"}:
                effect = flow_amount(flow, account.account_type, txn.amount) * (
                    -1 if metric == "net" and flow == "withdrawal" else 1)
            transactions.append({"id": str(txn.id) if getattr(txn, "id", None) else None, "date": txn.date, "account_name": account.name,
                                 "category_name": category.name if category else "Uncategorized",
                                 "description": txn.display_description, "signed_amount": txn.amount,
                                 "effect": effect})
        summary = self.summarize(rows, 12)
        total = (summary["total_income"] if metric == "income" else
                 summary["total_spending"] if metric == "spending" else
                 summary["income_less_spending"] if metric == "income_less_spending" else summary["flows"][metric])
        return {"transactions": transactions, "total": total, "metric": metric,
                "start": start, "end": end,
                "adjustment": total - sum((t["effect"] for t in transactions), ZERO)}
