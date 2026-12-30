"""CalculationService split into app/services/calc (ROADMAP ENG-9).

The facade keeps every method and helper name callers use, each method is
defined in exactly one module, and the shared Income/Spending conditions
compile to the SQL the queries used to spell out by hand.
"""
import inspect

import pytest
from sqlalchemy import and_
from sqlalchemy.dialects import postgresql

from app.models import Category, Transaction
from app.services.calc import filters
from app.services.calculations import CalculationService

METHODS = """__init__ _category_tree _latest_balances _holdings_values _property_linked_loan_ids
_asset_rows get_asset_breakdown get_asset_class_breakdown get_property_equity_totals
_compute_property_equity_totals get_current_balances spending_total income_total get_monthly_spending
get_monthly_income_sources get_monthly_contribution_breakdown build_cash_flow_sankey
get_monthly_comparison get_monthly_comparison_drilldown get_budget_snapshot
get_monthly_metric_transactions get_savings_investments_by_type get_savings_investments_history
get_real_estate_cash_flow get_net_worth_history snapshot_daily_account_balances
calculate_and_save_net_worth get_recent_transactions _get_net_worth_row_on_or_before
get_balance_change_snapshot _index_closes_sync _index_closes get_market_index_changes""".split()


def test_facade_keeps_every_method():
    for name in METHODS:
        assert callable(getattr(CalculationService, name)), name
    # The unused get_investment_contributions* were removed with the split.
    assert not hasattr(CalculationService, "get_investment_contributions")
    assert not hasattr(CalculationService, "get_investment_contributions_history")


def test_each_method_is_defined_once():
    owners = {}
    for cls in CalculationService.__mro__[1:-1]:
        for name, value in vars(cls).items():
            if not name.startswith("__") or name == "__init__":
                assert name not in owners, f"{name} in both {owners.get(name)} and {cls.__name__}"
                owners[name] = cls.__name__
    assert set(METHODS) <= set(owners)


def test_helper_names_still_import_from_calculations():
    from app.services.calculations import (  # noqa: F401
        DIRECTIONAL_ACCOUNT_TYPE_VALUES,
        DIRECTIONAL_ACCOUNT_TYPES,
        floor0,
        floored_flow_total,
        flow_amount,
        flow_amount_expr,
        owed_and_credit,
    )


def sql(expr):
    return str(expr.compile(dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True}))


@pytest.mark.parametrize("shared,by_hand", [
    (filters.counted_transaction(), and_(Transaction.is_transfer == False, Transaction.is_hidden == False)),  # noqa: E712
    (filters.spending_category(), Category.include_in_spending == True),  # noqa: E712
    (filters.spending_category(rental=False),
     and_(Category.include_in_spending == True, Category.include_in_real_estate_expense == False)),  # noqa: E712
    (filters.spending_category(rental=True),
     and_(Category.include_in_spending == True, Category.include_in_real_estate_expense == True)),  # noqa: E712
    (filters.income_category(),
     and_(Category.include_in_income == True, Category.include_in_spending == False)),  # noqa: E712
    (filters.income_category(rental=False),
     and_(Category.include_in_income == True, Category.include_in_spending == False,  # noqa: E712
          Category.include_in_real_estate_income == False)),  # noqa: E712
])
def test_shared_conditions_compile_to_the_old_sql(shared, by_hand):
    assert sql(shared) == sql(by_hand)
