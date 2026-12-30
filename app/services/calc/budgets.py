"""Budget actuals for a month.

Part of CalculationService (app/services/calculations.py), ROADMAP ENG-9.
"""
import uuid
from calendar import monthrange
from datetime import date
from decimal import Decimal

from sqlalchemy import and_, func, select

from app.models import Account, Budget, Category, Transaction
from app.services.calc.filters import counted_transaction
from app.services.category_rollup import ancestors, budget_actuals


class BudgetsMixin:
    async def get_budget_snapshot(self, year: int, month: int) -> dict:
        """Get high-level budget vs actual snapshot for a month."""
        start_date = date(year, month, 1)
        _, last_day = monthrange(year, month)
        end_date = date(year, month, last_day)

        budgets_result = await self.db.execute(
            select(Budget.id, Budget.category_id, Budget.monthly_amount, Category.name)
            .join(Category, Budget.category_id == Category.id)
            .order_by(Category.name)
        )
        budget_rows = budgets_result.all()

        if not budget_rows:
            return {
                "has_budgets": False,
                "budget_count": 0,
                "total_budget": Decimal("0"),
                "total_actual": Decimal("0"),
                "remaining": Decimal("0"),
                "utilization_pct": Decimal("0"),
                "over_budget_count": 0,
                "top_over_budget": [],
            }

        # C-18: a budget includes its subcategories' spending.
        tree = await self._category_tree()
        category_ids = [row.category_id for row in budget_rows]
        covered_ids = [uuid.UUID(key) for key in tree.nodes
                       if key in {str(c) for c in category_ids}
                       or any(a in {str(c) for c in category_ids} for a in ancestors(tree, key))]
        actual_result = await self.db.execute(
            select(
                Transaction.category_id,
                func.sum(Transaction.amount).label("net_amount"),
            )
            .join(Account, Transaction.account_id == Account.id)
            .where(
                and_(
                    Transaction.date >= start_date,
                    Transaction.date <= end_date,
                    counted_transaction(),
                    Account.is_active == True,
                    Account.show_transactions == True,
                    Transaction.category_id.in_(covered_ids),
                )
            )
            .group_by(Transaction.category_id)
        )
        actual_map = {
            row.category_id: (abs(row.net_amount) if row.net_amount and row.net_amount < 0 else Decimal("0"))
            for row in actual_result
        }

        rolled = budget_actuals(category_ids, actual_map, tree)
        total_budget = Decimal("0")
        total_actual = rolled["total_actual"]
        over_budget_items = []
        over_budget_count = 0

        for row in budget_rows:
            budget_amount = row.monthly_amount or Decimal("0")
            actual_amount = rolled["per_budget"][str(row.category_id)]
            if str(row.category_id) not in rolled["nested"]:
                total_budget += budget_amount

            over_amount = actual_amount - budget_amount
            if over_amount > 0:
                over_budget_count += 1
                over_budget_items.append(
                    {
                        "category_name": row.name,
                        "over_amount": over_amount,
                    }
                )

        over_budget_items.sort(key=lambda item: item["over_amount"], reverse=True)
        remaining = total_budget - total_actual
        utilization_pct = (
            (total_actual / total_budget * 100)
            if total_budget > 0
            else Decimal("0")
        )

        return {
            "has_budgets": True,
            "budget_count": len(budget_rows),
            "total_budget": total_budget,
            "total_actual": total_actual,
            "remaining": remaining,
            "utilization_pct": utilization_pct,
            "over_budget_count": over_budget_count,
            "top_over_budget": over_budget_items[:3],
        }
