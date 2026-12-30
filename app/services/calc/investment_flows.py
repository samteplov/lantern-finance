"""Savings and investment flows by type and month, and rental cash flow.

Part of CalculationService (app/services/calculations.py), ROADMAP ENG-9.
"""
from calendar import monthrange
from datetime import date
from decimal import Decimal

from dateutil.relativedelta import relativedelta
from sqlalchemy import and_, func, or_, select

from app.models import (
    Account,
    AccountType,
    Category,
    Transaction,
)
from app.services.calc.filters import counted_transaction
from app.services.calc.flows import (
    floor0,
    flow_amount_expr,
)
from app.timeutils import local_today
from app import brand


class InvestmentFlowsMixin:
    async def get_savings_investments_by_type(self, year: int, month: int) -> dict:
        """Get current-month investment flow totals by flow type.

        Uses Category.investment_flow_type:
        - contribution
        - employer_match
        - withdrawal
        """
        start_date = date(year, month, 1)
        _, last_day = monthrange(year, month)
        end_date = date(year, month, last_day)

        result = await self.db.execute(
            select(
                Category.investment_flow_type,
                func.sum(flow_amount_expr()).label("total"),
            )
            .join(Transaction, Transaction.category_id == Category.id)
            .join(Account, Transaction.account_id == Account.id)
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
                            Category.INVESTMENT_FLOW_WITHDRAWAL,
                        ]
                    ),
                )
            )
            .group_by(Category.investment_flow_type, Account.id)  # floored per account (C-4)
        )

        totals_by_flow = {
            Category.INVESTMENT_FLOW_CONTRIBUTION: Decimal("0"),
            Category.INVESTMENT_FLOW_EMPLOYER_MATCH: Decimal("0"),
            Category.INVESTMENT_FLOW_WITHDRAWAL: Decimal("0"),
        }
        for flow_type, amount in result:
            totals_by_flow[flow_type] += floor0(amount)

        contribution_total = totals_by_flow[Category.INVESTMENT_FLOW_CONTRIBUTION]
        employer_match_total = totals_by_flow[Category.INVESTMENT_FLOW_EMPLOYER_MATCH]
        withdrawal_total = totals_by_flow[Category.INVESTMENT_FLOW_WITHDRAWAL]
        gross_contributions = contribution_total + employer_match_total
        net_contributions = gross_contributions - withdrawal_total

        types = [
            {
                "key": Category.INVESTMENT_FLOW_CONTRIBUTION,
                "name": "Contributions",
                "color": brand.GOOD,
                "amount": contribution_total,
                "signed_amount": contribution_total,
            },
            {
                "key": Category.INVESTMENT_FLOW_EMPLOYER_MATCH,
                "name": "Employer Match",
                "color": brand.TEAL,
                "amount": employer_match_total,
                "signed_amount": employer_match_total,
            },
            {
                "key": Category.INVESTMENT_FLOW_WITHDRAWAL,
                "name": "Withdrawals",
                "color": brand.BAD,
                "amount": withdrawal_total,
                "signed_amount": -withdrawal_total,
            },
        ]

        return {
            "year": year,
            "month": month,
            "types": types,
            "gross_contributions": gross_contributions,
            "net_contributions": net_contributions,
            "total": net_contributions,
            "has_activity": any(item["amount"] > 0 for item in types),
        }

    async def get_savings_investments_history(self, months: int = 6) -> dict:
        """Get monthly contribution trend split by retirement/non-retirement/HYSA/match."""
        first_of_current_month = local_today().replace(day=1)
        month_starts = [
            first_of_current_month - relativedelta(months=i)
            for i in range(months - 1, -1, -1)
        ]
        history_start = month_starts[0]
        _, current_month_last_day = monthrange(
            first_of_current_month.year,
            first_of_current_month.month,
        )
        history_end = date(
            first_of_current_month.year,
            first_of_current_month.month,
            current_month_last_day,
        )

        result = await self.db.execute(
            select(
                func.date_trunc("month", Transaction.date).label("month_bucket"),
                Category.investment_flow_type,
                Account.is_retirement,
                Account.account_type,
                func.sum(flow_amount_expr()).label("total"),
            )
            .join(Account, Transaction.account_id == Account.id)
            .join(Category, Transaction.category_id == Category.id)
            .where(
                and_(
                    Transaction.date >= history_start,
                    Transaction.date <= history_end,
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
                Account.id,  # one row per account and month, floored below (C-4)
            )
            .order_by("month_bucket", Category.investment_flow_type)
        )

        month_totals: dict[date, dict[str, Decimal]] = {
            m: {
                "retirement_contributions": Decimal("0"),
                "non_retirement_contributions": Decimal("0"),
                "employer_match": Decimal("0"),
                "hysa_savings": Decimal("0"),
            }
            for m in month_starts
        }

        for month_bucket, flow_type, is_retirement, account_type, amount in result:
            month_key = month_bucket.date().replace(day=1)
            if month_key not in month_totals:
                continue
            normalized_amount = floor0(amount)
            if flow_type == Category.INVESTMENT_FLOW_EMPLOYER_MATCH:
                month_totals[month_key]["employer_match"] += normalized_amount
                continue
            is_savings_account = account_type in {
                AccountType.SAVINGS,
                AccountType.SAVINGS.value,
            }
            # Retirement wins over savings everywhere (docs/metrics.md).
            if is_retirement:
                month_totals[month_key]["retirement_contributions"] += normalized_amount
            elif is_savings_account:
                month_totals[month_key]["hysa_savings"] += normalized_amount
            else:
                month_totals[month_key]["non_retirement_contributions"] += normalized_amount

        retirement_data = [
            month_totals[m]["retirement_contributions"] for m in month_starts
        ]
        non_retirement_data = [
            month_totals[m]["non_retirement_contributions"] for m in month_starts
        ]
        employer_match_data = [month_totals[m]["employer_match"] for m in month_starts]
        hysa_data = [month_totals[m]["hysa_savings"] for m in month_starts]
        total_data = [
            retirement_data[i]
            + non_retirement_data[i]
            + employer_match_data[i]
            + hysa_data[i]
            for i in range(len(month_starts))
        ]

        series = [
            {
                "name": "Retirement Contributions",
                "color": brand.PRIMARY,
                "data": retirement_data,
            },
            {
                "name": "Non-Retirement Contributions",
                "color": brand.GOOD,
                "data": non_retirement_data,
            },
            {
                "name": "Employer Match",
                "color": brand.TEAL,
                "data": employer_match_data,
            },
            {
                "name": "HYSA Savings",
                "color": brand.VIOLET,
                "data": hysa_data,
            },
        ]

        return {
            "labels": [m.strftime("%b %Y") for m in month_starts],
            "series": series,
            "total_series": total_data,
        }

    async def get_real_estate_cash_flow(self, year: int, month: int) -> dict:
        """Get real-estate cash flow based on category inclusion flags."""
        start_date = date(year, month, 1)
        _, last_day = monthrange(year, month)
        end_date = date(year, month, last_day)

        # C-21: signed sums, so a refund on an expense category reduces
        # expenses and a reversed rent payment reduces income; both used to be
        # dropped. A category flagged both ways still splits by sign.
        income_result = await self.db.execute(
            select(func.sum(Transaction.amount))
            .join(Account, Transaction.account_id == Account.id)
            .join(Category, Transaction.category_id == Category.id)
            .where(
                and_(
                    Transaction.date >= start_date,
                    Transaction.date <= end_date,
                    or_(Transaction.amount > 0, Category.include_in_real_estate_expense == False),
                    counted_transaction(),
                    Account.is_active == True,
                    Category.include_in_real_estate_income == True,
                )
            )
        )
        total_income = income_result.scalar_one_or_none() or Decimal("0")

        expense_result = await self.db.execute(
            select(func.sum(Transaction.amount))
            .join(Account, Transaction.account_id == Account.id)
            .join(Category, Transaction.category_id == Category.id)
            .where(
                and_(
                    Transaction.date >= start_date,
                    Transaction.date <= end_date,
                    or_(Transaction.amount < 0, Category.include_in_real_estate_income == False),
                    counted_transaction(),
                    Account.is_active == True,
                    Category.include_in_real_estate_expense == True,
                )
            )
        )
        total_expenses = -(expense_result.scalar_one_or_none() or Decimal("0"))

        income_categories_result = await self.db.execute(
            select(Category.name)
            .where(Category.include_in_real_estate_income == True)
            .order_by(Category.name)
        )
        income_categories = [row[0] for row in income_categories_result]

        expense_categories_result = await self.db.execute(
            select(Category.name)
            .where(Category.include_in_real_estate_expense == True)
            .order_by(Category.name)
        )
        expense_categories = [row[0] for row in expense_categories_result]

        return {
            "year": year,
            "month": month,
            "total_income": total_income,
            "total_expenses": total_expenses,
            "net": total_income - total_expenses,
            "income_categories": income_categories,
            "expense_categories": expense_categories,
        }
