import asyncio
from datetime import datetime
from decimal import Decimal

from app.models.account import AccountType
from app.services.calculations import CalculationService


class FakeResult:
    def __init__(self, rows=None, scalar=None):
        self._rows = rows or []
        self._scalar = scalar

    def __iter__(self):
        return iter(self._rows)

    def scalar_one_or_none(self):
        return self._scalar

    def scalars(self):
        """First column of each row; a lone scalar result counts as one row."""
        if self._rows:
            return iter(r[0] if isinstance(r, tuple) else r for r in self._rows)
        return iter([] if self._scalar is None else [self._scalar])


class CaptureSession:
    def __init__(self, results):
        self.results = list(results)
        self.statements = []

    async def execute(self, statement):
        self.statements.append(statement)
        return self.results.pop(0)


def test_monthly_spending_queries_respect_category_inclusion_flags():
    db = CaptureSession(
        [
            FakeResult(rows=[]),      # categorized spending rows
            FakeResult(scalar=None),  # uncategorized spending
            FakeResult(rows=[]),      # savings/investments flows
            FakeResult(scalar=None),  # non-retirement contributions
            FakeResult(scalar=None),  # income
        ]
    )
    service = CalculationService(db)

    result = asyncio.run(service.get_monthly_spending(2026, 1))

    assert result["total_spending"] == Decimal("0")
    assert result["total_savings_investments"] == Decimal("0")
    assert result["total_income"] == Decimal("0")
    assert result["net"] == Decimal("0")

    spending_sql = str(db.statements[0]).lower()
    savings_sql = str(db.statements[2]).lower()
    non_retirement_contrib_sql = str(db.statements[3]).lower()
    income_sql = str(db.statements[4]).lower()

    assert "include_in_spending" in spending_sql
    assert "investment_flow_type" in savings_sql
    # Contributions paid from income reduce Net; paycheck-deducted ones don't (P0-2).
    assert "contributions_from_paycheck = false" in non_retirement_contrib_sql
    assert "investment_flow_type = " in non_retirement_contrib_sql
    assert "include_in_income" in income_sql
    assert "include_in_spending = false" in income_sql
    assert "category_id is null" not in income_sql


def test_monthly_spending_totals_are_calculated_from_query_results():
    db = CaptureSession(
        [
            FakeResult(
                rows=[
                    ("cat-id", "Groceries", "#22C55E", Decimal("-120.00")),
                ]
            ),
            FakeResult(scalar=Decimal("-30.00")),
            FakeResult(
                rows=[
                    ("contribution", Decimal("80.00")),
                ]
            ),
            FakeResult(scalar=Decimal("40.00")),
            FakeResult(rows=[("pay", Decimal("250.00"))]),
        ]
    )
    service = CalculationService(db)

    result = asyncio.run(service.get_monthly_spending(2026, 1))

    assert result["total_spending"] == Decimal("150.00")
    assert result["total_savings_investments"] == Decimal("80.00")
    assert result["non_retirement_contributions"] == Decimal("40.00")
    assert result["total_income"] == Decimal("250.00")
    assert result["net"] == Decimal("60.00")
    assert len(result["categories"]) == 2
    assert result["categories"][0]["name"] == "Groceries"
    assert result["categories"][1]["name"] == "Uncategorized"


def test_monthly_spending_nets_positive_offsets_in_spending_categories():
    db = CaptureSession(
        [
            FakeResult(
                rows=[
                    ("cat-id", "Subscriptions", "#EF4444", Decimal("-90.00")),
                ]
            ),
            FakeResult(scalar=Decimal("-10.00")),
            FakeResult(rows=[]),
            FakeResult(scalar=Decimal("30.00")),
            FakeResult(rows=[("pay", Decimal("200.00"))]),
        ]
    )
    service = CalculationService(db)

    result = asyncio.run(service.get_monthly_spending(2026, 1))

    assert result["total_spending"] == Decimal("100.00")
    assert result["total_income"] == Decimal("200.00")
    assert result["non_retirement_contributions"] == Decimal("30.00")
    assert result["net"] == Decimal("70.00")
    assert result["categories"][0]["name"] == "Subscriptions"
    assert result["categories"][0]["amount"] == Decimal("90.00")


def test_real_estate_cash_flow_uses_configured_categories():
    db = CaptureSession(
        [
            FakeResult(scalar=Decimal("3200.00")),   # income total
            FakeResult(scalar=Decimal("-950.00")),   # expense total
            FakeResult(rows=[("Rental Income",)]),   # income categories
            FakeResult(rows=[("Rental Expense",)]),  # expense categories
        ]
    )
    service = CalculationService(db)

    result = asyncio.run(service.get_real_estate_cash_flow(2026, 2))

    assert result["total_income"] == Decimal("3200.00")
    assert result["total_expenses"] == Decimal("950.00")
    assert result["net"] == Decimal("2250.00")
    assert result["income_categories"] == ["Rental Income"]
    assert result["expense_categories"] == ["Rental Expense"]


def test_savings_investments_by_type_uses_configured_categories():
    db = CaptureSession(
        [
            FakeResult(
                rows=[
                    ("contribution", Decimal("1200.00")),
                    ("employer_match", Decimal("350.00")),
                    ("withdrawal", Decimal("250.00")),
                ]
            ),
        ]
    )
    service = CalculationService(db)

    result = asyncio.run(service.get_savings_investments_by_type(2026, 2))

    assert result["gross_contributions"] == Decimal("1550.00")
    assert result["net_contributions"] == Decimal("1300.00")
    assert result["total"] == Decimal("1300.00")
    assert len(result["types"]) == 3
    assert result["types"][0]["name"] == "Contributions"
    assert result["types"][1]["name"] == "Employer Match"
    assert result["types"][2]["name"] == "Withdrawals"


def test_savings_investments_history_returns_series_per_type(monkeypatch):
    # The fixture rows are Jan/Feb 2026; pin "today" so the 2-month window
    # covers them regardless of when the suite runs.
    # Services read "today" through app.timeutils.local_today() (C-9).
    import app.services.calc.investment_flows as calculations_module
    from datetime import date as real_date

    monkeypatch.setattr(calculations_module, "local_today", lambda: real_date(2026, 2, 15))
    db = CaptureSession(
        [
            FakeResult(
                rows=[
                    (datetime(2026, 1, 1), "contribution", True, AccountType.INVESTMENT, Decimal("900.00")),
                    (datetime(2026, 2, 1), "contribution", False, AccountType.INVESTMENT, Decimal("1200.00")),
                    (datetime(2026, 2, 1), "employer_match", True, AccountType.INVESTMENT, Decimal("300.00")),
                    (datetime(2026, 2, 1), "contribution", False, AccountType.SAVINGS, Decimal("200.00")),
                ]
            ),
        ]
    )
    service = CalculationService(db)

    result = asyncio.run(service.get_savings_investments_history(months=2))

    assert len(result["labels"]) == 2
    assert len(result["series"]) == 4
    assert result["series"][0]["name"] == "Retirement Contributions"
    assert result["series"][0]["data"] == [Decimal("900.00"), Decimal("0")]
    assert result["series"][1]["name"] == "Non-Retirement Contributions"
    assert result["series"][1]["data"] == [Decimal("0"), Decimal("1200.00")]
    assert result["series"][2]["name"] == "Employer Match"
    assert result["series"][2]["data"] == [Decimal("0"), Decimal("300.00")]
    assert result["series"][3]["name"] == "HYSA Savings"
    assert result["series"][3]["data"] == [Decimal("0"), Decimal("200.00")]
    assert result["total_series"] == [Decimal("900.00"), Decimal("1700.00")]
