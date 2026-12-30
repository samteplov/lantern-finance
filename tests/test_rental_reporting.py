from datetime import date
from decimal import Decimal as D
from types import SimpleNamespace as NS
from app.services.rental_reporting import summarize, performance


def row(amount, day=date(2026, 1, 1), category="Other", **flags):
    return NS(
        rental_category=NS(is_capital_improvement=category == "Capital improvements"),
        expense_category=category,
        transaction=NS(
            amount=D(amount),
            date=day,
            is_hidden=flags.get("hidden", False),
            is_transfer=flags.get("transfer", False),
            category=flags.get("txn_category"),
        ),
    )


def test_month_year_breakdown_and_exclusions():
    rows = [
        row("2000"),
        row("-900", category="Mortgage payments"),
        row("-100", date(2026, 2, 1)),
        row("-400", hidden=True),
        row("-300", transfer=True),
        row("999", date(2025, 1, 1)),
    ]
    assert summarize(rows, 2026, 1) == dict(
        income=D(2000),
        expenses=D(900),
        net=D(1100),
        breakdown={"Mortgage payments": D(900)},
    )
    assert summarize(rows, 2026)["net"] == D(1000)
    assert summarize([], 2026)["net"] == 0


def test_return_counts_principal_through_equity_and_capex_once():
    rows = [
        row("12000"),
        row("-6000", category="Mortgage payments"),
        row("-2000", category="Capital improvements"),
        row("99999", date(2099, 1, 1)),
        row("-1000", hidden=True),
    ]
    result = performance(rows, D(20000), D(30000), date(2026, 12, 31))
    assert result["net"] == D(4000)
    assert result["total_return"] == D(14000)
    assert result["basis"] == D(22000)
    assert result["roi"] == D(14000) / D(22000) * 100


def test_missing_inputs_zero_basis_and_negative_return():
    assert performance([], None, D(100))["total_return"] is None
    assert performance([], D(100), None)["roi"] is None
    assert performance([], D(0), D(100))["roi"] is None
    assert performance([], D(100), D(50))["roi"] == -50


# C-21 (approved 12-27): money back on a rental expense.
REPAIRS = NS(include_in_real_estate_expense=True, include_in_real_estate_income=False)
RENT = NS(include_in_real_estate_expense=False, include_in_real_estate_income=True)


def test_c21_refund_reduces_its_expense_not_income():
    rows = [
        row("2000", txn_category=RENT),
        row("-500", category="Maintenance & repairs", txn_category=REPAIRS),
        row("100", category="Maintenance & repairs", txn_category=REPAIRS),
    ]
    result = summarize(rows, 2026, 1)
    assert result["income"] == D(2000)  # was 2,100
    assert result["expenses"] == D(400)  # was 500
    assert result["breakdown"] == {"Maintenance & repairs": D(400)}
    assert result["net"] == D(1600)  # unchanged


def test_c21_positive_rows_without_an_expense_category_stay_income():
    uncategorized = row("1500")
    both = row("50", txn_category=NS(include_in_real_estate_expense=True, include_in_real_estate_income=True))
    assert summarize([uncategorized, both], 2026, 1)["income"] == D(1550)


def test_c21_refunded_capital_improvement_leaves_the_basis():
    rows = [
        row("-10000", category="Capital improvements", txn_category=REPAIRS),
        row("2000", category="Capital improvements", txn_category=REPAIRS),
    ]
    assert performance(rows, D(50000), D(80000), today=date(2026, 12, 31))["basis"] == D(58000)  # was 60,000


def test_c21_reversed_rent_reduces_income_like_the_top_card():
    rows = [row("2000", txn_category=RENT), row("-2000", txn_category=RENT), row("-300", txn_category=REPAIRS)]
    result = summarize(rows, 2026, 1)
    assert (result["income"], result["expenses"], result["net"]) == (0, D(300), D(-300))
