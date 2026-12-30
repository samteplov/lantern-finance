"""CalculationService: the financial math behind the dashboard, Reports,
budgets and investments pages (ROADMAP ENG-9).

The code lives in app/services/calc/, one module per area; this class puts
them together, so callers keep using `CalculationService(db)` and the helper
names below. One instance per request: it caches the category tree, the latest
balances, holdings values and property equity (PERF-1).

- calc/balances.py: balances, assets, property equity, net-worth snapshots
- calc/cash_flow.py: monthly spending and income, contributions, the Sankey
- calc/comparison.py: Monthly Comparison and its drilldowns
- calc/budgets.py: budget actuals
- calc/investment_flows.py: savings/investment flows, rental cash flow
- calc/market.py: dashboard market index changes
- calc/flows.py, calc/filters.py: shared helpers and the Income/Spending conditions
"""
from app.services.calc.balances import BalancesMixin
from app.services.calc.base import CalculationBase
from app.services.calc.budgets import BudgetsMixin
from app.services.calc.cash_flow import CashFlowMixin
from app.services.calc.comparison import ComparisonMixin
from app.services.calc.flows import (  # noqa: F401 (re-exported)
    DIRECTIONAL_ACCOUNT_TYPE_VALUES,
    DIRECTIONAL_ACCOUNT_TYPES,
    floor0,
    floored_flow_total,
    flow_amount,
    flow_amount_expr,
    owed_and_credit,
)
from app.services.calc.investment_flows import InvestmentFlowsMixin
from app.services.calc.market import MarketMixin


class CalculationService(
    BalancesMixin,
    CashFlowMixin,
    ComparisonMixin,
    BudgetsMixin,
    InvestmentFlowsMixin,
    MarketMixin,
    CalculationBase,
):
    """Every calculation, on one AsyncSession (see the module docstring)."""
