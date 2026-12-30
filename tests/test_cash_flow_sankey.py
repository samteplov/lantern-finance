import asyncio
from collections import defaultdict
from decimal import Decimal

from starlette.requests import Request

from app.routers import reports
from app.services.calculations import CalculationService
from tests.test_calculations import CaptureSession, FakeResult


def monthly(income, spending_categories, contributions="0"):
    categories = [
        {"id": cid, "name": name, "color": "#123456", "amount": Decimal(amount)}
        for cid, name, amount in spending_categories
    ]
    total_spending = sum((c["amount"] for c in categories), Decimal("0"))
    return {
        "categories": categories,
        "total_income": Decimal(income),
        "total_spending": total_spending,
        "non_retirement_contributions": Decimal(contributions),
        "total_savings_investments": Decimal("0"),
        "net": Decimal(income) - total_spending - Decimal(contributions),
    }


def source(cid, name, amount):
    return {"id": cid, "name": name, "color": "#00AA00", "amount": Decimal(amount)}


def flows(sankey):
    inflow, outflow = defaultdict(Decimal), defaultdict(Decimal)
    for link in sankey["links"]:
        outflow[link["source"]] += Decimal(link["amount"])
        inflow[link["target"]] += Decimal(link["amount"])
    return inflow, outflow


def test_surplus_month_balances_and_matches_monthly_totals():
    data = monthly("5000", [("g", "Groceries", "600"), ("r", "Rent", "2000"), (None, "Uncategorized", "50")], "400")
    sankey = CalculationService.build_cash_flow_sankey(
        data, [source("pay", "Paycheck", "4500"), source("int", "Interest", "500")]
    )
    nodes = {n["id"]: n for n in sankey["nodes"]}
    inflow, outflow = flows(sankey)

    # Hub nodes conserve money: what comes in goes out.
    assert inflow["income"] == outflow["income"] == Decimal("5000")
    assert inflow["spending"] == outflow["spending"] == Decimal("2650")
    assert inflow["saved"] == outflow["saved"] == Decimal("400")
    assert Decimal(nodes["surplus"]["amount"]) == data["net"] == Decimal("1950")
    assert sankey["surplus"] == "1950" and sankey["shortfall"] == "0"
    assert "shortfall" not in nodes and "income:other" not in nodes
    # Without a breakdown, income-funded contributions still show (as "Other savings").
    assert Decimal(nodes["saved:other_savings"]["amount"]) == Decimal("400")

    # Spending categories sorted largest first; uncategorized gets a stable id.
    categories = [n for n in sankey["nodes"] if n["id"].startswith("category:")]
    assert [n["label"] for n in categories] == ["Rent", "Groceries", "Uncategorized"]
    assert "category:uncategorized" in nodes
    # Amounts are strings so JSON never carries float rounding.
    assert all(isinstance(link["amount"], str) for link in sankey["links"])


def test_shortfall_month_draws_from_savings():
    sankey = CalculationService.build_cash_flow_sankey(
        monthly("1000", [("r", "Rent", "1500")], "100"), [source("pay", "Paycheck", "1000")]
    )
    nodes = {n["id"]: n for n in sankey["nodes"]}
    inflow, outflow = flows(sankey)
    assert Decimal(nodes["shortfall"]["amount"]) == Decimal("600")
    assert nodes["shortfall"]["label"] == "From savings"
    assert inflow["income"] == outflow["income"] == Decimal("1600")
    assert "surplus" not in nodes
    assert sankey["shortfall"] == "600"


def test_spending_with_no_income_is_all_from_savings():
    sankey = CalculationService.build_cash_flow_sankey(monthly("0", [("g", "Groceries", "80")]), [])
    ids = [n["id"] for n in sankey["nodes"]]
    assert ids[0] == "shortfall"
    assert {link["source"] for link in sankey["links"] if link["target"] == "income"} == {"shortfall"}


def test_unexplained_income_shown_as_other_income():
    sankey = CalculationService.build_cash_flow_sankey(
        monthly("1000", [("g", "Groceries", "100")]), [source("pay", "Paycheck", "900")]
    )
    nodes = {n["id"]: n for n in sankey["nodes"]}
    assert Decimal(nodes["income:other"]["amount"]) == Decimal("100")


def breakdown(retirement="0", employer_match="0", brokerage="0", hysa="0"):
    return {
        "retirement": Decimal(retirement),
        "employer_match": Decimal(employer_match),
        "brokerage": Decimal(brokerage),
        "hysa": Decimal(hysa),
    }


def test_all_contribution_types_shown_without_changing_income_or_surplus():
    data = monthly("6000", [("r", "Rent", "2000")], contributions="700")
    sankey = CalculationService.build_cash_flow_sankey(
        data,
        [source("pay", "Paycheck", "6000")],
        breakdown(retirement="900", employer_match="300", brokerage="500", hysa="200"),
    )
    nodes = {n["id"]: n for n in sankey["nodes"]}
    inflow, outflow = flows(sankey)

    # Income and Surplus are identical to the Monthly Summary / Net.
    assert inflow["income"] == outflow["income"] == Decimal("6000")
    assert Decimal(nodes["surplus"]["amount"]) == data["net"] == Decimal("3300")
    # Only brokerage + HYSA come out of Income; payroll-funded flows enter separately.
    income_to_saved = [l for l in sankey["links"] if l["source"] == "income" and l["target"] == "saved"]
    assert [Decimal(l["amount"]) for l in income_to_saved] == [Decimal("700")]
    assert outflow["payroll"] == Decimal("900") and outflow["employer"] == Decimal("300")
    assert nodes["payroll"]["column"] == 0 and nodes["employer"]["column"] == 0

    # Saved & invested balances and splits into every account type.
    assert inflow["saved"] == outflow["saved"] == Decimal("1900")
    assert sankey["total_saved"] == "1900"
    destinations = {n["label"]: Decimal(n["amount"]) for n in sankey["nodes"] if n["id"].startswith("saved:")}
    assert destinations == {
        "Retirement": Decimal("900"),
        "Employer match": Decimal("300"),
        "Brokerage": Decimal("500"),
        "HYSA / savings": Decimal("200"),
    }
    # Savings destinations sit below spending categories in the last column.
    last_column = [n["id"] for n in sankey["nodes"] if n["column"] == 3]
    assert last_column[0] == "category:r"


def test_breakdown_gap_and_overshoot_reconcile_to_net():
    gap = CalculationService.build_cash_flow_sankey(
        monthly("1000", [], contributions="300"), [], breakdown(brokerage="250")
    )
    gap_nodes = {n["id"]: Decimal(n["amount"]) for n in gap["nodes"]}
    assert gap_nodes["saved:brokerage"] == Decimal("250")
    assert gap_nodes["saved:other_savings"] == Decimal("50")

    over = CalculationService.build_cash_flow_sankey(
        monthly("1000", [], contributions="300"), [], breakdown(brokerage="250", hysa="100")
    )
    over_nodes = {n["id"]: Decimal(n["amount"]) for n in over["nodes"]}
    assert over_nodes["saved:brokerage"] == Decimal("300")
    assert "saved:hysa" not in over_nodes and "saved:other_savings" not in over_nodes
    assert Decimal(over["surplus"]) == Decimal("700")


def test_payroll_only_month_still_renders():
    sankey = CalculationService.build_cash_flow_sankey(
        monthly("0", []), [], breakdown(retirement="500", employer_match="100")
    )
    ids = {n["id"] for n in sankey["nodes"]}
    assert ids == {"payroll", "employer", "saved", "saved:retirement", "saved:employer_match"}
    assert sankey["shortfall"] == "0"


def test_contribution_breakdown_classifies_like_investments_trend():
    db = CaptureSession([
        FakeResult(rows=[
            # (flow, is_retirement, account_type, contributions_from_paycheck, total)
            ("contribution", True, "investment", True, Decimal("900")),    # 401k, from the paycheck
            ("contribution", True, "savings", False, Decimal("40")),       # retirement wins over savings
            ("employer_match", True, "investment", True, Decimal("300")),  # match is never payroll_funded
            ("contribution", False, "investment", False, Decimal("500")),  # brokerage
            ("contribution", None, "savings", False, Decimal("200")),      # HYSA (null = non-retirement)
            ("contribution", False, "checking", False, None),
            ("contribution", True, "investment", False, Decimal("60")),    # IRA funded from checking
        ])
    ])
    result = asyncio.run(CalculationService(db).get_monthly_contribution_breakdown(2026, 1))
    assert result == {
        "retirement": Decimal("1000"),
        "employer_match": Decimal("300"),
        "brokerage": Decimal("500"),
        "hysa": Decimal("200"),
        "payroll_funded": Decimal("900"),
    }
    sql = str(db.statements[0]).lower()
    for fragment in ("investment_flow_type in", "is_transfer = false", "is_hidden = false",
                     "is_active = true", "group by"):
        assert fragment in sql


def test_empty_month_has_no_nodes():
    sankey = CalculationService.build_cash_flow_sankey(monthly("0", []), [])
    assert sankey["nodes"] == [] and sankey["links"] == []


def test_income_sources_use_same_filters_as_income_total():
    db = CaptureSession([
        FakeResult(rows=[
            ("pay", "Paycheck", "#00AA00", Decimal("4000.00")),
            ("zero", "Empty", "#000000", Decimal("0")),
        ])
    ])
    rows = asyncio.run(
        CalculationService(db).get_monthly_income_sources(2026, 1, respect_show_transactions=True)
    )
    assert rows == [{"id": "pay", "name": "Paycheck", "color": "#00AA00", "amount": Decimal("4000.00")}]
    sql = str(db.statements[0]).lower()
    # C-19: no money-in-only filter, so corrections net against income.
    assert "transactions.amount >" not in sql
    for fragment in (
        "is_transfer = false", "is_hidden = false",
        "is_active = true", "show_transactions = true",
        "include_in_income = true", "include_in_spending = false", "group by",
    ):
        assert fragment in sql


def test_reports_page_renders_sankey_and_escapes_names(monkeypatch):
    data = monthly("3000", [("x", "<script>bad</script>", "500")])

    async def fake_monthly(self, year, month, respect_show_transactions=False):
        return data

    async def fake_sources(self, year, month, respect_show_transactions=False):
        return [source("pay", "Paycheck", "3000")]

    async def fake_history(self, days=None):
        return []

    async def fake_breakdown(self, year, month):
        return breakdown(retirement="800")

    async def fake_balances(self):
        return {"accounts": [], "total_assets": Decimal("0")}

    monkeypatch.setattr(CalculationService, "get_monthly_spending", fake_monthly)
    monkeypatch.setattr(CalculationService, "get_monthly_income_sources", fake_sources)
    monkeypatch.setattr(CalculationService, "get_monthly_contribution_breakdown", fake_breakdown)
    monkeypatch.setattr(CalculationService, "get_net_worth_history", fake_history)
    monkeypatch.setattr(CalculationService, "get_current_balances", fake_balances)

    request = Request({"type": "http", "headers": [], "path": "/reports", "query_string": b""})
    response = asyncio.run(reports.reports_index(request, db=None, year=2026, month=1, period=None))
    html = response.body.decode()

    assert 'id="cash-flow-sankey"' in html
    assert "/static/js/cash-flow-sankey.js" in html
    assert "$2,500.00 left over" in html
    assert "Payroll deductions" in html
    assert "<script>bad</script>" not in html
    # Existing summary still rendered from the same totals.
    assert "$3,000.00" in html


def test_reports_page_empty_month_shows_placeholder(monkeypatch):
    async def fake_empty_breakdown():
        return breakdown()

    async def fake_monthly(self, year, month, respect_show_transactions=False):
        return monthly("0", [])

    async def fake_empty(self, *args, **kwargs):
        return []

    async def fake_balances(self):
        return {"accounts": [], "total_assets": Decimal("0")}

    monkeypatch.setattr(CalculationService, "get_monthly_spending", fake_monthly)
    monkeypatch.setattr(CalculationService, "get_monthly_income_sources", fake_empty)
    monkeypatch.setattr(CalculationService, "get_monthly_contribution_breakdown",
                        lambda self, y, m: fake_empty_breakdown())
    monkeypatch.setattr(CalculationService, "get_net_worth_history", fake_empty)
    monkeypatch.setattr(CalculationService, "get_current_balances", fake_balances)

    request = Request({"type": "http", "headers": [], "path": "/reports", "query_string": b""})
    html = asyncio.run(reports.reports_index(request, db=None, year=2026, month=1, period=None)).body.decode()
    assert "No income or spending for this month" in html
    assert "cash-flow-sankey.js" not in html


# --- Annual report -----------------------------------------------------------

from datetime import date  # noqa: E402

from app.services.annual_reports import AnnualReportService  # noqa: E402
from tests.test_annual_reports import row  # noqa: E402


def annual_rows():
    return [
        row("6000", category_id="pay", category_name="Paycheck", category_color="#00AA00",
            include_in_spending=False),
        row("-1500", category_id="rent", category_name="Rent", category_color="#FF0000"),
        row("-200", category_id=None, category_name=None),  # uncategorized spending
        row("900", account_id="k401", account_name="401k", is_retirement=True,
            account_type="investment", category_id="c", category_name="Contribution",
            include_in_income=False, include_in_spending=False, investment_flow_type="contribution"),
        row("300", account_id="k401", account_name="401k", is_retirement=True,
            account_type="investment", category_id="m", category_name="Match",
            include_in_income=False, include_in_spending=False, investment_flow_type="employer_match"),
        row("500", account_id="brk", account_name="Brokerage", account_type="investment",
            asset_class="stocks", category_id="c", category_name="Contribution",
            include_in_income=False, include_in_spending=False, investment_flow_type="contribution"),
        row("200", account_id="hysa", account_name="HYSA", account_type="savings",
            category_id="c", category_name="Contribution",
            include_in_income=False, include_in_spending=False, investment_flow_type="contribution"),
        row("100", account_id="brk", account_name="Brokerage", account_type="investment",
            category_id="w", category_name="Withdrawal",
            include_in_income=False, include_in_spending=False, investment_flow_type="withdrawal"),
    ]


def test_annual_summary_keeps_colors_and_account_types():
    report = AnnualReportService.summarize(annual_rows(), 1)
    colors = {c["name"]: c["color"] for c in report["categories"] + report["income_sources"]}
    assert colors == {"Paycheck": "#00AA00", "Rent": "#FF0000", "Uncategorized": "#9CA3AF"}
    types = {a["id"]: a["account_type"] for a in report["accounts"]}
    assert types == {"k401": "investment", "brk": "investment", "hysa": "savings"}
    # Rows without a color (drilldowns, older callers) still summarize.
    legacy = AnnualReportService.summarize([row("-10")], 1)
    assert legacy["categories"][0]["color"] == "#6B7280"


def test_annual_contribution_breakdown_matches_monthly_rules():
    report = AnnualReportService.summarize(annual_rows(), 1)
    assert AnnualReportService.contribution_breakdown(report["accounts"]) == {
        "retirement": Decimal("900"),
        "employer_match": Decimal("300"),
        "brokerage": Decimal("500"),
        "hysa": Decimal("200"),
        # these rows predate the setting: retirement means paycheck-funded
        "payroll_funded": Decimal("900"),
    }


def test_annual_sankey_matches_report_totals():
    report = AnnualReportService.summarize(annual_rows(), 1)
    sankey = AnnualReportService.cash_flow_sankey(report)
    nodes = {n["id"]: Decimal(n["amount"]) for n in sankey["nodes"]}
    inflow, outflow = flows(sankey)

    assert inflow["income"] == outflow["income"] == report["total_income"] == Decimal("6000")
    assert inflow["spending"] == outflow["spending"] == report["total_spending"] == Decimal("1700")
    # Left over is after brokerage/HYSA saving (unlike "Income less spending").
    assert nodes["surplus"] == report["income_less_spending"] - Decimal("700") == Decimal("3600")
    assert inflow["saved"] == outflow["saved"] == Decimal("1900")
    assert nodes["payroll"] == Decimal("900") and nodes["employer"] == Decimal("300")
    assert nodes["saved:brokerage"] == Decimal("500") and nodes["saved:hysa"] == Decimal("200")
    assert "category:uncategorized" in nodes
    # Withdrawals are not part of the diagram.
    assert not any("withdraw" in n["label"].lower() for n in sankey["nodes"])


def test_get_report_includes_sankey_and_queries_category_color():
    db = CaptureSession([FakeResult(rows=annual_rows())])
    report = asyncio.run(AnnualReportService(db).get_report(2026, date(2026, 1, 31)))
    assert report["cash_flow_sankey"]["nodes"]
    assert "categories.color" in str(db.statements[0]).lower()


def test_annual_page_renders_sankey_and_escapes_names():
    rows = annual_rows()
    rows[1].category_name = "<script>bad</script>"
    report = AnnualReportService.summarize(rows, 1)
    report |= dict(year=2026, start=date(2026, 1, 1), end=date(2026, 1, 31), is_ytd=True,
                   cash_flow_sankey=AnnualReportService.cash_flow_sankey(report))
    html = reports.templates.get_template("reports/annual.html").render(
        report=report, years=[2026],
        request=Request({"type": "http", "headers": [], "path": "/reports/annual"}))
    assert 'id="cash-flow-sankey"' in html
    assert "/static/js/cash-flow-sankey.js" in html
    assert "$3,600.00 left over" in html
    assert "<script>bad</script>" not in html


def test_annual_page_without_activity_shows_placeholder():
    report = AnnualReportService.summarize([], 1)
    report |= dict(year=2026, start=date(2026, 1, 1), end=date(2026, 1, 31), is_ytd=True,
                   cash_flow_sankey=AnnualReportService.cash_flow_sankey(report))
    html = reports.templates.get_template("reports/annual.html").render(
        report=report, years=[2026],
        request=Request({"type": "http", "headers": [], "path": "/reports/annual"}))
    assert "No income or spending for this period" in html
    assert "cash-flow-sankey.js" not in html
