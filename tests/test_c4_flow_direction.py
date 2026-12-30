"""ROADMAP C-4 (approved 12-27): investment flows count by direction.

On savings and investment accounts a contribution (or match) is money in, and
money out in that category (a reversal) reduces it; a withdrawal is money out,
and money in reduces it. Other account types keep the old sign-blind amount.
Each (account, month, flow) is floored at 0.

Adds to the one-month scenario in test_totals_consistency (TSP 500 + match
250 from the paycheck, IRA 600 and HYSA 200 paid from income; Net 5,700):
- the IRA's 600 is reversed (-600)           -> IRA contributes 0
- a HYSA withdrawal of 100, 30 put back      -> withdrawals 70
- an "Other"-type HSA with a contribution recorded as money out (-80)
                                              -> 80, as before C-4
- a brokerage account whose only row is a -50 contribution
                                              -> floors to 0, not -50

Contributions 500 + 0 + 200 + 80 + 0 = 780, match 250, withdrawals 70.
Paid from income: 0 + 200 + 80 + 0 = 280, so Net = 7,000 - 500 - 280 = 6,220.
Before C-4: contributions 2,030 and Net 5,470.
"""
from decimal import Decimal as D

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker

from app.models import Account, AccountType, Category, Transaction
from app.services.annual_reports import AnnualReportService
from app.services.calculations import CalculationService, flow_amount, floored_flow_total
from app.services.investments import InvestmentAnalyticsService
from app.services.planning import PlanningService
from tests.test_totals_consistency import calc_for, current, db_engine  # noqa: F401 (fixture)

W = Category.INVESTMENT_FLOW_WITHDRAWAL


async def add_flows(engine, today):
    async with async_sessionmaker(engine)() as db:
        def named(model, name):
            return db.scalar(select(model).where(model.name == name))

        ira, hysa = await named(Account, "IRA"), await named(Account, "HYSA")
        contribution = await named(Category, "Contribution")
        withdrawal = Category(name="Withdrawal", include_in_spending=False, investment_flow_type=W)
        hsa = Account(name="HSA", account_type=AccountType.OTHER, institution="Bank")
        brokerage = Account(name="Brokerage", account_type=AccountType.INVESTMENT, institution="Bank")
        db.add_all([withdrawal, hsa, brokerage])
        await db.flush()

        def txn(acct, amount, desc, cat):
            db.add(Transaction(account_id=acct.id, date=today, amount=D(amount), description=desc,
                               category_id=cat.id))

        txn(ira, "-600", "IRA contribution reversed", contribution)
        txn(hysa, "-100", "HYSA withdrawal", withdrawal)
        txn(hysa, "30", "Withdrawal partly put back", withdrawal)
        txn(hsa, "-80", "HSA contribution", contribution)
        txn(brokerage, "-50", "Brokerage deposit reversed", contribution)
        await db.commit()


async def test_every_page_counts_flows_by_direction(db_engine):  # noqa: F811
    backend, engine, today = db_engine
    await add_flows(engine, today)
    async with calc_for(engine) as calc:
        monthly = await calc.get_monthly_spending(today.year, today.month, respect_show_transactions=True)
        assert monthly["non_retirement_contributions"] == D("280")
        assert monthly["total_savings_investments"] == D("960")  # 780 + 250 - 70
        assert monthly["net"] == D("6220")

        breakdown = await calc.get_monthly_contribution_breakdown(today.year, today.month)
        assert breakdown == {"retirement": D("500"), "employer_match": D("250"), "brokerage": D("80"),
                             "hysa": D("200"), "payroll_funded": D("500")}
        # The Sankey still balances with these inputs.
        sankey = CalculationService.build_cash_flow_sankey(monthly, [], breakdown)
        links = {(link["source"], link["target"]): D(link["amount"]) for link in sankey["links"]}
        assert sum(v for (s, t), v in links.items() if t == "saved") == \
            sum(v for (s, t), v in links.items() if s == "saved")

        by_type = await calc.get_savings_investments_by_type(today.year, today.month)
        amounts = {t["key"]: t["amount"] for t in by_type["types"]}
        assert amounts == {"contribution": D("780"), "employer_match": D("250"), "withdrawal": D("70")}

        flows = await calc.get_monthly_metric_transactions(today.year, today.month, "investment_flows",
                                                           respect_show_transactions=True)
        assert flows["total"] == D("960")
        reversal = next(t for t in flows["transactions"] if t["description"] == "IRA contribution reversed")
        assert reversal["signed_amount"] == D("-600")
        put_back = next(t for t in flows["transactions"] if t["description"] == "Withdrawal partly put back")
        assert put_back["signed_amount"] == D("30")  # reduces withdrawals, so it adds to net flows
        contributions = await calc.get_monthly_metric_transactions(
            today.year, today.month, "investment_contributions", respect_show_transactions=True)
        assert contributions["total"] == D("1030")  # 780 + 250

        report = await AnnualReportService(calc.db).get_report(today.year, today=today)
        assert {k: report["flows"][k] for k in ("contribution", "employer_match", "withdrawal")} == \
            {"contribution": D("780"), "employer_match": D("250"), "withdrawal": D("70")}
        month = report["months"][today.month - 1]
        assert (month["contribution"], month["withdrawal"]) == (D("780"), D("70"))
        drill = await AnnualReportService(calc.db).get_drilldown(today.year, "contribution", today=today)
        assert drill["total"] == D("780")
        assert sum(t["effect"] for t in drill["transactions"]) + drill["adjustment"] == drill["total"]

        defaults = await PlanningService(calc.db).get_default_monthly_contributions(months=1)
        assert (defaults["retirement"], defaults["cash"], defaults["taxable"], defaults["employer_match"]) == \
            (D("500.00"), D("200.00"), D("80.00"), D("250.00"))

        if backend == "postgres":
            comparison = await calc.get_monthly_comparison(months=3)
            assert current(comparison, "contributions") == D("780")
            assert current(comparison, "employer_contributions") == D("250")
            assert current(comparison, "net") == monthly["net"]
            mc = await calc.get_monthly_comparison_drilldown(
                year=today.year, month=today.month, section="contributions", bucket="personal",
                respect_show_transactions=True)
            assert mc["total"] == D("780")

            history = await calc.get_savings_investments_history(months=1)
            series = {s["name"]: s["data"][-1] for s in history["series"]}
            assert series["Retirement Contributions"] == D("500")
            assert series["HYSA Savings"] == D("200")

            trend = await InvestmentAnalyticsService(calc.db)._build_monthly_flow_trend("all")
            point = trend["points"][-1]
            assert (point["retirement_contributions"], point["hysa_savings"],
                    point["non_retirement_contributions"]) == (500.0, 200.0, 80.0)


@pytest.mark.parametrize("flow, account_type, amount, expected", [
    ("contribution", AccountType.INVESTMENT, "500", "500"),
    ("contribution", AccountType.INVESTMENT, "-500", "-500"),   # a reversal
    ("employer_match", AccountType.SAVINGS, "-25", "-25"),
    ("withdrawal", AccountType.INVESTMENT, "-100", "100"),
    ("withdrawal", AccountType.SAVINGS, "30", "-30"),          # put back
    ("contribution", AccountType.CHECKING, "-500", "500"),     # other types: as before
    ("withdrawal", AccountType.OTHER, "40", "40"),
    ("contribution", "investment", "-5", "-5"),                # plain strings work too
    ("contribution", AccountType.INVESTMENT, None, "0"),
])
def test_flow_amount(flow, account_type, amount, expected):
    assert flow_amount(flow, account_type, D(amount) if amount else None) == D(expected)


def test_floored_flow_total():
    rows = [(("a", "contribution"), D("500")), (("a", "contribution"), D("-600")),
            (("b", "contribution"), D("200")), (("c", "contribution"), D("-50"))]
    assert floored_flow_total(rows) == D("200")


async def test_investment_performance_uses_the_signed_flows(db_engine):  # noqa: F811
    """Performance (gain = end - start - net flows) sums by direction, unfloored:
    a reversal really took the money back out. Its drilldown total matches."""
    _, engine, today = db_engine
    await add_flows(engine, today)
    async with async_sessionmaker(engine)() as db:
        hysa = await db.scalar(select(Account).where(Account.name == "HYSA"))
        brokerage = await db.scalar(select(Account).where(Account.name == "Brokerage"))
        service = InvestmentAnalyticsService(db)
        summaries = [{"id": str(a.id), "name": a.name, "institution": a.institution, "is_manual": False}
                     for a in (hysa, brokerage)]
        rows, _, _ = await service._build_account_performance_rows(summaries, "1m")
        by_name = {r["name"]: r for r in rows}
        assert by_name["HYSA"]["contributions"] == D("200")
        assert by_name["HYSA"]["withdrawals"] == D("70")
        assert by_name["Brokerage"]["contributions"] == D("-50")  # not floored here
        drill = await service.get_account_flow_drilldown(str(brokerage.id), "1m", "contribution")
        assert drill["total"] == D("-50")
        drill = await service.get_account_flow_drilldown(str(hysa.id), "1m", "withdrawal")
        assert drill["total"] == D("70")


async def test_a_reversal_in_a_later_month_leaves_the_original_month(db_engine):  # noqa: F811
    """The floor is per account *and month*: Planning (6-month averages) and the
    Annual Report must not net a reversal against an earlier month."""
    from datetime import date, timedelta

    _, engine, today = db_engine
    last_month = (today.replace(day=1) - timedelta(days=1)).replace(day=15)
    year = today.year - 1
    async with async_sessionmaker(engine)() as db:
        contribution = await db.scalar(select(Category).where(Category.name == "Contribution"))
        brokerage = Account(name="Brokerage", account_type=AccountType.INVESTMENT, institution="Bank")
        db.add(brokerage)
        await db.flush()
        for when, amount in [(last_month, "300"), (today, "-300"),
                             (date(year, 3, 10), "400"), (date(year, 4, 10), "-400")]:
            db.add(Transaction(account_id=brokerage.id, date=when, amount=D(amount),
                               description="Brokerage", category_id=contribution.id))
        await db.commit()
    async with calc_for(engine) as calc:
        defaults = await PlanningService(calc.db).get_default_monthly_contributions(months=2)
        # 300 last month + 0 this month (floored), over 2 months; netting would give 0.
        assert defaults["taxable"] == D("150.00")
        report = await AnnualReportService(calc.db).get_report(year, today=today)
        assert report["flows"]["contribution"] == D("400")
        assert (report["months"][2]["contribution"], report["months"][3]["contribution"]) == (D("400"), D("0"))
        drill = await AnnualReportService(calc.db).get_drilldown(year, "contribution", today=today)
        assert drill["total"] == D("400") and drill["adjustment"] == D("400")


async def test_flow_drilldown_shows_reversals_and_the_floor(db_engine):  # noqa: F811
    from app.routers.reports import templates

    _, engine, today = db_engine
    await add_flows(engine, today)
    async with calc_for(engine) as calc:
        flows = await calc.get_monthly_metric_transactions(today.year, today.month, "investment_flows",
                                                           respect_show_transactions=True)
    # Listed rows: 500 + 250 + 600 - 600 + 200 - 100 + 30 + 80 - 50 = 910; the
    # brokerage's lone -50 floors to 0, so the total is 960 and the gap shows.
    assert sum(t["signed_amount"] for t in flows["transactions"]) == D("910")
    assert flows["adjustment"] == D("50")
    html = templates.get_template("reports/partials/drilldown.html").render(
        drilldown=flows, month_label="This month", request=None)
    assert "-$600.00" in html and "Adjustment" in html and "+$50.00" in html
