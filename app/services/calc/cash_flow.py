"""Monthly spending and income, contributions by month, the cash-flow Sankey, recent transactions.

Part of CalculationService (app/services/calculations.py), ROADMAP ENG-9.
"""
from calendar import monthrange
from datetime import date
from decimal import Decimal

from sqlalchemy import and_, func, select

from app.models import Account, AccountType, Category, Transaction
from app.services.calc.filters import (
    counted_transaction,
    income_category,
    spending_category,
)
from app.services.calc.flows import (
    floor0,
    flow_amount_expr,
)
from app.services.category_rollup import roll_up
from app import brand


class CashFlowMixin:
    @staticmethod
    def spending_total(rows) -> Decimal:
        """Spending the way the Spending cards count it (ROADMAP C-2).

        ``rows`` are (category_id, amount) pairs for one period. Each category
        nets its purchases and refunds and counts only when the result is money
        out: a month where a category's refunds exceed its purchases adds 0,
        not a negative amount. Uncategorized rows count money out only. The
        drilldowns used to add every row, so such a refund lowered their total
        below the card's.
        """
        per_category: dict = {}
        uncategorized = Decimal("0")
        for category_id, amount in rows:
            if category_id is None:
                if amount < 0:
                    uncategorized -= amount
            else:
                per_category[category_id] = per_category.get(category_id, Decimal("0")) + amount
        return uncategorized + sum((-net for net in per_category.values() if net < 0), Decimal("0"))

    @staticmethod
    def income_total(rows) -> Decimal:
        """Income the way the Income cards count it (ROADMAP C-19).

        ``rows`` are (category_id, amount) pairs for one period, all in income
        categories. Each category nets money in against money out (a paycheck
        correction or reversal) and counts only when the result is money in:
        the mirror of spending_total. Before C-19, money out in an income
        category was ignored, so a reversed paycheck still counted in full.
        """
        per_category: dict = {}
        for category_id, amount in rows:
            per_category[category_id] = per_category.get(category_id, Decimal("0")) + amount
        return sum((net for net in per_category.values() if net > 0), Decimal("0"))

    async def get_monthly_spending(
        self,
        year: int,
        month: int,
        respect_show_transactions: bool = False,
    ) -> dict:
        """Get spending breakdown for a month."""
        start_date = date(year, month, 1)
        _, last_day = monthrange(year, month)
        end_date = date(year, month, last_day)
        account_visibility_condition = (
            Account.show_transactions == True if respect_show_transactions else True
        )
        savings_account_visibility_condition = True

        # Get spending by category (excluding hidden transactions).
        # Include both debits and credits so credits/refunds offset category spending.
        result = await self.db.execute(
            select(
                Category.id,
                Category.name,
                Category.color,
                func.sum(Transaction.amount).label("total"),
            )
            .join(Transaction, Transaction.category_id == Category.id)
            .join(Account, Transaction.account_id == Account.id)
            .where(
                and_(
                    Transaction.date >= start_date,
                    Transaction.date <= end_date,
                    counted_transaction(),
                    Account.is_active == True,
                    account_visibility_condition,
                    spending_category(),
                )
            )
            .group_by(Category.id, Category.name, Category.color)
            .order_by(func.sum(Transaction.amount))
        )

        categories = []
        total_spending = Decimal("0")
        for cat_id, name, color, total in result:
            # Only negative net totals represent net spending after offsets.
            amount = abs(total) if total < 0 else Decimal("0")
            if amount == 0:
                continue
            categories.append({
                "id": str(cat_id),
                "name": name,
                "color": color,
                "amount": amount,
            })
            total_spending += amount

        # Get uncategorized spending (excluding hidden transactions)
        result = await self.db.execute(
            select(func.sum(Transaction.amount))
            .join(Account, Transaction.account_id == Account.id)
            .where(
                and_(
                    Transaction.date >= start_date,
                    Transaction.date <= end_date,
                    Transaction.amount < 0,
                    counted_transaction(),
                    Transaction.category_id.is_(None),
                    Account.is_active == True,
                    account_visibility_condition,
                )
            )
        )
        uncategorized = result.scalar_one_or_none()
        if uncategorized:
            uncategorized_amount = abs(uncategorized)
            categories.append({
                "id": None,
                "name": "Uncategorized",
                "color": "#9CA3AF",
                "amount": uncategorized_amount,
            })
            total_spending += uncategorized_amount
        # C-18: subcategories add into their parent, after each was netted.
        tree = await self._category_tree()
        if tree.has_children():
            categories = sorted(roll_up(categories, tree), key=lambda c: c["amount"], reverse=True)

        # Get savings/investments net activity (contributions + match - withdrawals)
        result = await self.db.execute(
            select(
                Category.investment_flow_type,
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
                    savings_account_visibility_condition,
                    Category.investment_flow_type.in_(
                        [
                            Category.INVESTMENT_FLOW_CONTRIBUTION,
                            Category.INVESTMENT_FLOW_EMPLOYER_MATCH,
                            Category.INVESTMENT_FLOW_WITHDRAWAL,
                        ]
                    ),
                )
            )
            .group_by(Category.investment_flow_type, Account.id)  # one row per account (C-4 floor)
        )
        flow_totals = {
            Category.INVESTMENT_FLOW_CONTRIBUTION: Decimal("0"),
            Category.INVESTMENT_FLOW_EMPLOYER_MATCH: Decimal("0"),
            Category.INVESTMENT_FLOW_WITHDRAWAL: Decimal("0"),
        }
        for flow_type, amount in result:
            flow_totals[flow_type] += floor0(amount)
        total_savings_investments = (
            flow_totals[Category.INVESTMENT_FLOW_CONTRIBUTION]
            + flow_totals[Category.INVESTMENT_FLOW_EMPLOYER_MATCH]
            - flow_totals[Category.INVESTMENT_FLOW_WITHDRAWAL]
        )

        # Contributions paid from money already counted as income (IRA from
        # checking, brokerage, HYSA) reduce monthly Net. Ones deducted from the
        # paycheck (Account.contributions_from_paycheck: TSP, 401(k)) don't: the
        # paycheck already arrived without them. The key keeps its old name,
        # "non_retirement_contributions", for templates and callers.
        non_retirement_contrib_result = await self.db.execute(
            select(func.sum(flow_amount_expr()))
            .join(Account, Transaction.account_id == Account.id)
            .join(Category, Transaction.category_id == Category.id)
            .where(
                and_(
                    Transaction.date >= start_date,
                    Transaction.date <= end_date,
                    counted_transaction(),
                    Account.is_active == True,
                    Account.contributions_from_paycheck == False,
                    Category.investment_flow_type == Category.INVESTMENT_FLOW_CONTRIBUTION,
                )
            )
            .group_by(Account.id)
        )
        non_retirement_contributions = sum(
            (floor0(amount) for amount in non_retirement_contrib_result.scalars()), Decimal("0")
        )

        # Income: each income category's money in minus money out (C-19).
        result = await self.db.execute(
            select(Transaction.category_id, func.sum(Transaction.amount))
            .join(Account, Transaction.account_id == Account.id)
            .join(Category, Transaction.category_id == Category.id)
            .where(
                and_(
                    Transaction.date >= start_date,
                    Transaction.date <= end_date,
                    counted_transaction(),
                    Account.is_active == True,
                    account_visibility_condition,
                    income_category(),
                )
            )
            .group_by(Transaction.category_id)
        )
        total_income = self.income_total((cat, amount or Decimal("0")) for cat, amount in result)

        return {
            "year": year,
            "month": month,
            "categories": categories,
            "total_spending": total_spending,
            "total_savings_investments": total_savings_investments,
            "non_retirement_contributions": non_retirement_contributions,
            "total_income": total_income,
            "net": total_income - total_spending - non_retirement_contributions,
        }

    async def get_monthly_income_sources(
        self,
        year: int,
        month: int,
        respect_show_transactions: bool = False,
    ) -> list[dict]:
        """Income for a month, grouped by category.

        Uses exactly the same filters as the income total in
        get_monthly_spending, so the rows sum to ``total_income``.
        """
        start_date = date(year, month, 1)
        _, last_day = monthrange(year, month)
        end_date = date(year, month, last_day)
        account_visibility_condition = (
            Account.show_transactions == True if respect_show_transactions else True
        )
        result = await self.db.execute(
            select(
                Category.id,
                Category.name,
                Category.color,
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
                    income_category(),
                )
            )
            .group_by(Category.id, Category.name, Category.color)
            .order_by(func.sum(Transaction.amount).desc())
        )
        sources = [
            {"id": str(cat_id), "name": name, "color": color, "amount": total}
            for cat_id, name, color, total in result
            if total and total > 0
        ]
        # C-18: subcategories add into their parent, after each was netted.
        return sorted(roll_up(sources, await self._category_tree()),
                      key=lambda c: c["amount"], reverse=True)

    async def get_monthly_contribution_breakdown(self, year: int, month: int) -> dict:
        """Contributions for a month, split by where the money went.

        Buckets match the Investments page's monthly trend chart:
        - retirement: contributions into retirement accounts (whether Net
          subtracts them depends on payroll_funded, not on this bucket)
        - employer_match: all employer-match flows
        - hysa: non-retirement contributions into savings accounts
        - brokerage: all other non-retirement contributions
        - payroll_funded: contributions (in any bucket but employer_match) to
          accounts with ``contributions_from_paycheck``. The rest of the
          retirement + hysa + brokerage total is what get_monthly_spending
          calls ``non_retirement_contributions`` (paid from income).
        """
        start_date = date(year, month, 1)
        _, last_day = monthrange(year, month)
        end_date = date(year, month, last_day)
        result = await self.db.execute(
            select(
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
                Category.investment_flow_type,
                Account.is_retirement,
                Account.account_type,
                Account.contributions_from_paycheck,
                Account.id,  # one row per account, floored below (C-4)
            )
        )
        buckets = {
            "retirement": Decimal("0"),
            "employer_match": Decimal("0"),
            "brokerage": Decimal("0"),
            "hysa": Decimal("0"),
            "payroll_funded": Decimal("0"),
        }
        for flow_type, is_retirement, account_type, from_paycheck, amount in result:
            amount = floor0(amount)
            if flow_type == Category.INVESTMENT_FLOW_EMPLOYER_MATCH:
                buckets["employer_match"] += amount
                continue
            if from_paycheck:
                buckets["payroll_funded"] += amount
            if is_retirement:
                buckets["retirement"] += amount
            elif account_type in {AccountType.SAVINGS, AccountType.SAVINGS.value}:
                buckets["hysa"] += amount
            else:
                buckets["brokerage"] += amount
        return buckets

    SANKEY_COLORS = {
        "income": brand.GOOD,
        "spending": brand.BAD,
        "saved": brand.ACCENT,
        "surplus": brand.MINT,
        "shortfall": brand.ORANGE,
        "other_income": brand.LIME,
        "payroll": brand.SKY,
        # Same colors as the Investments page's contribution trend chart.
        "retirement": brand.PRIMARY,
        "employer_match": brand.TEAL,
        "brokerage": brand.GOOD,
        "hysa": brand.VIOLET,
    }

    SANKEY_SAVINGS_BUCKETS = (
        ("retirement", "Retirement"),
        ("employer_match", "Employer match"),
        ("brokerage", "Brokerage"),
        ("hysa", "HYSA / savings"),
    )

    @classmethod
    def build_cash_flow_sankey(
        cls,
        monthly: dict,
        income_sources: list[dict],
        contribution_breakdown: dict | None = None,
    ) -> dict:
        """Turn monthly totals into nodes/links for the Sankey renderer.

        Columns: 0 sources, 1 Income, 2 Spending/Saved & invested/Surplus,
        3 spending categories and contribution destinations.

        Contributions paid from income (``non_retirement_contributions``, the
        amount already subtracted from Net: brokerage, HYSA, an IRA funded
        from checking) come out of Income. Paycheck-deducted contributions
        (``payroll_funded`` in the breakdown; TSP, 401(k)) and employer match
        enter from their own sources straight into "Saved & invested" instead
        of inflating Income or Spending. If outflows exceed income, a
        "From savings" source covers the shortfall so every node balances.
        Amounts are serialized as strings to avoid float rounding.
        """
        zero = Decimal("0")
        colors = cls.SANKEY_COLORS
        total_income = monthly["total_income"] or zero
        total_spending = monthly["total_spending"] or zero
        contributions = monthly["non_retirement_contributions"] or zero
        outflows = total_spending + contributions

        breakdown = {key: zero for key, _ in cls.SANKEY_SAVINGS_BUCKETS}
        breakdown.update(contribution_breakdown or {})
        # Older breakdowns have no payroll_funded: then every retirement
        # contribution was treated as payroll-funded.
        payroll_retirement = breakdown.get("payroll_funded", breakdown["retirement"])
        employer_match = breakdown["employer_match"]
        # The destination buckets must add up to what flows in (from income
        # plus from payroll). If they fall short (e.g. no breakdown given),
        # show the difference as "Other savings"; if they overshoot, fall back
        # to payroll -> Retirement and income -> one combined bucket.
        income_funded_gap = (contributions + payroll_retirement
                             - breakdown["retirement"] - breakdown["brokerage"] - breakdown["hysa"])
        if income_funded_gap < 0:
            breakdown["retirement"], breakdown["brokerage"], breakdown["hysa"] = (
                payroll_retirement, contributions, zero)
            income_funded_gap = zero
        breakdown["other_savings"] = income_funded_gap
        total_saved = contributions + payroll_retirement + employer_match

        nodes: list[dict] = []
        links: list[dict] = []

        def add_node(node_id, label, color, column, amount):
            nodes.append({
                "id": node_id,
                "label": label,
                "color": color,
                "column": column,
                "amount": str(amount),
            })

        def add_link(source, target, amount):
            if amount > 0:
                links.append({"source": source, "target": target, "amount": str(amount)})

        if total_income <= 0 and outflows <= 0 and total_saved <= 0:
            return {
                "nodes": [],
                "links": [],
                "total_income": str(zero),
                "total_outflows": str(zero),
                "total_saved": str(zero),
                "surplus": str(zero),
                "shortfall": str(zero),
            }

        # Column 0: income sources (rows should sum to total_income; any gap
        # is shown as "Other income" so the diagram never disagrees with totals).
        source_total = zero
        for source in income_sources:
            node_id = f"income:{source['id']}"
            add_node(node_id, source["name"], source["color"], 0, source["amount"])
            add_link(node_id, "income", source["amount"])
            source_total += source["amount"]
        remainder = total_income - source_total
        if remainder > 0:
            add_node("income:other", "Other income", colors["other_income"], 0, remainder)
            add_link("income:other", "income", remainder)

        shortfall = outflows - total_income if outflows > total_income else zero
        surplus = total_income - outflows if total_income > outflows else zero
        if shortfall > 0:
            add_node("shortfall", "From savings", colors["shortfall"], 0, shortfall)
            add_link("shortfall", "income", shortfall)
        # Payroll-funded savings never pass through take-home income.
        if payroll_retirement > 0:
            add_node("payroll", "Payroll deductions", colors["payroll"], 0, payroll_retirement)
            add_link("payroll", "saved", payroll_retirement)
        if employer_match > 0:
            add_node("employer", "Employer match", colors["employer_match"], 0, employer_match)
            add_link("employer", "saved", employer_match)

        # Column 1: the hub take-home money flows through.
        if total_income + shortfall > 0:
            add_node("income", "Income", colors["income"], 1, total_income + shortfall)

        # Column 2: where the money went.
        if total_spending > 0:
            add_node("spending", "Spending", colors["spending"], 2, total_spending)
            add_link("income", "spending", total_spending)
        if total_saved > 0:
            add_node("saved", "Saved & invested", colors["saved"], 2, total_saved)
            add_link("income", "saved", contributions)
        if surplus > 0:
            add_node("surplus", "Surplus", colors["surplus"], 2, surplus)
            add_link("income", "surplus", surplus)

        # Column 3: spending by category (largest first), then savings destinations.
        for category in sorted(monthly["categories"], key=lambda c: c["amount"], reverse=True):
            node_id = f"category:{category['id'] or 'uncategorized'}"
            add_node(node_id, category["name"], category["color"], 3, category["amount"])
            add_link("spending", node_id, category["amount"])
        for key, label in (*cls.SANKEY_SAVINGS_BUCKETS, ("other_savings", "Other savings")):
            amount = breakdown[key]
            if amount > 0:
                add_node(f"saved:{key}", label, colors.get(key, colors["saved"]), 3, amount)
                add_link("saved", f"saved:{key}", amount)

        return {
            "nodes": nodes,
            "links": links,
            "total_income": str(total_income),
            "total_outflows": str(outflows),
            "total_saved": str(total_saved),
            "surplus": str(surplus),
            "shortfall": str(shortfall),
        }

    async def get_recent_transactions(self, limit: int = 10) -> list[dict]:
        """Get recent transactions across all accounts."""
        result = await self.db.execute(
            select(Transaction, Account.name.label("account_name"), Category.name.label("category_name"))
            .join(Account, Transaction.account_id == Account.id)
            .outerjoin(Category, Transaction.category_id == Category.id)
            .where(and_(
                Account.is_active == True,
                Account.show_transactions == True,
                Transaction.is_hidden == False,
            ))
            .order_by(Transaction.date.desc(), Transaction.created_at.desc())
            .limit(limit)
        )

        transactions = []
        for txn, account_name, category_name in result:
            transactions.append({
                "id": str(txn.id),
                "date": txn.date.isoformat(),
                "description": txn.display_description,
                "amount": txn.amount,
                "account": account_name,
                "category": category_name,
                "is_transfer": txn.is_transfer,
            })

        return transactions
