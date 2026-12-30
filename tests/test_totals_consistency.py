"""The dashboard, Monthly Comparison, drilldowns and Sankeys agree (ROADMAP P0-2, C-2, C-3).

One month with every case:
- income 5,000 (salary) plus rent 2,000 in a rental income category
- spending: groceries 300; electronics bought 100 and refunded 400, so that
  category nets +300 and adds 0 (C-2); 50 uncategorized; rental repairs 150
- a rental "management fee" category with the rental flag but Spending off,
  which the dashboard and Monthly Comparison don't count (C-3)
- contributions: TSP 500 from the paycheck, IRA 600 funded from checking (the
  checking side marked as a transfer), HYSA 200, employer match 250

Dashboard: income 7,000, spending 500, contributions paid from income 800
(IRA + HYSA), Net 5,700. Monthly Comparison must give the same Net.
"""
import asyncio
from contextlib import asynccontextmanager
from datetime import date
from decimal import Decimal

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker

from app.database import get_db
from app.models import Account, AccountType, Category, Transaction
from app.services.annual_reports import AnnualReportService
from app.services.calculations import CalculationService
from tests.seed_data import make_database

D = Decimal
C, M = Category.INVESTMENT_FLOW_CONTRIBUTION, Category.INVESTMENT_FLOW_EMPLOYER_MATCH


async def build(engine):
    today = date.today()
    async with async_sessionmaker(engine, expire_on_commit=False)() as db:
        def account(name, kind, **kw):
            a = Account(name=name, account_type=kind, institution="Bank", **kw)
            db.add(a)
            return a

        checking = account("Checking", AccountType.CHECKING)
        tsp = account("TSP", AccountType.INVESTMENT, is_retirement=True, contributions_from_paycheck=True)
        ira = account("IRA", AccountType.INVESTMENT, is_retirement=True, contributions_from_paycheck=False)
        hysa = account("HYSA", AccountType.SAVINGS)

        def category(name, **kw):
            c = Category(name=name, **{"include_in_income": False, "include_in_spending": True, **kw})
            db.add(c)
            return c

        salary = category("Salary", include_in_income=True, include_in_spending=False)
        rent = category("Rent", include_in_income=True, include_in_spending=False,
                        include_in_real_estate_income=True)
        groceries = category("Groceries")
        electronics = category("Electronics")
        repairs = category("Rental Repairs", include_in_real_estate_expense=True)
        mgmt = category("Mgmt Fee", include_in_spending=False, include_in_real_estate_expense=True)
        contribution = category("Contribution", include_in_spending=False, investment_flow_type=C)
        match = category("Match", include_in_spending=False, investment_flow_type=M)
        await db.flush()

        def txn(acct, amount, desc, cat=None, **kw):
            db.add(Transaction(account_id=acct.id, date=today, amount=D(amount), description=desc,
                               category_id=cat.id if cat else None, **kw))

        txn(checking, "5000", "Payroll", salary)
        txn(checking, "2000", "Tenant rent", rent)
        txn(checking, "-300", "Market", groceries)
        txn(checking, "-100", "Cable", electronics)
        txn(checking, "400", "TV returned", electronics)
        txn(checking, "-50", "Unknown merchant")
        txn(checking, "-150", "Plumber", repairs)
        txn(checking, "-80", "Property manager", mgmt)
        txn(tsp, "500", "TSP contribution", contribution)
        txn(tsp, "250", "Agency match", match)
        txn(ira, "600", "IRA deposit", contribution)
        txn(checking, "-600", "TRANSFER TO IRA", is_transfer=True)
        txn(hysa, "200", "HYSA deposit", contribution)
        await db.commit()
    return today


@pytest.fixture(params=["sqlite", "postgres"])
def db_engine(request, tmp_path):
    engine, cleanup = make_database(request.param, tmp_path)
    today = asyncio.run(build(engine))
    yield request.param, engine, today
    cleanup()


@asynccontextmanager
async def calc_for(engine):
    """A CalculationService on its own session, closed even if the test fails.

    A failed assertion that left the session open would hold a transaction, and
    make_database's cleanup (DROP SCHEMA) would wait on it forever.
    """
    async with async_sessionmaker(engine, expire_on_commit=False)() as session:
        yield CalculationService(session)


def current(comparison, key):
    return next(r for r in comparison["summary_rows"] if r["key"] == key)["values"][-1]


async def test_dashboard_net_counts_ira_but_not_tsp(db_engine):
    _, engine, today = db_engine
    async with calc_for(engine) as calc:
        monthly = await calc.get_monthly_spending(today.year, today.month, respect_show_transactions=True)
    assert monthly["total_income"] == D("7000")
    assert monthly["total_spending"] == D("500")  # 300 + 0 (refund > purchase) + 50 + 150
    assert monthly["non_retirement_contributions"] == D("800")  # IRA 600 + HYSA 200; not TSP
    assert monthly["net"] == D("5700")
    assert {c["name"] for c in monthly["categories"]} == {"Groceries", "Uncategorized", "Rental Repairs"}


async def test_monthly_comparison_matches_the_dashboard(db_engine):
    backend, engine, today = db_engine
    if backend != "postgres":
        pytest.skip("Monthly Comparison uses date_trunc (Postgres only)")
    async with calc_for(engine) as calc:
        monthly = await calc.get_monthly_spending(today.year, today.month, respect_show_transactions=True)
        comparison = await calc.get_monthly_comparison(months=3)

    assert current(comparison, "income") == D("5000")
    assert current(comparison, "rental_income") == D("2000")
    assert current(comparison, "spending") == D("350")  # groceries + uncategorized
    assert current(comparison, "rental_expense") == D("150")  # repairs; the mgmt fee counts nowhere
    assert current(comparison, "income") + current(comparison, "rental_income") == monthly["total_income"]
    assert current(comparison, "spending") + current(comparison, "rental_expense") == monthly["total_spending"]
    # The Contributions row still shows all three; only Net leaves out the TSP.
    assert current(comparison, "contributions") == D("1300")
    assert current(comparison, "net") == monthly["net"] == D("5700")

    spending = next(s for s in comparison["sections"] if s["key"] == "spending")["rows"]
    uncategorized = next(r for r in spending if r["category_id"] == "uncategorized")
    assert uncategorized["category_name"] == "Uncategorized" and uncategorized["values"][-1] == D("50")
    rental = next(s for s in comparison["sections"] if s["key"] == "rental_expense")["rows"]
    assert [r["category_name"] for r in rental] == ["Rental Repairs"]


async def test_unticking_the_paycheck_setting_lowers_net_on_both_pages(db_engine):
    backend, engine, today = db_engine
    async with async_sessionmaker(engine)() as db:
        tsp = await db.scalar(select(Account).where(Account.name == "TSP"))
        tsp.contributions_from_paycheck = False
        await db.commit()
    async with calc_for(engine) as calc:
        monthly = await calc.get_monthly_spending(today.year, today.month)
        assert monthly["net"] == D("5200")
        if backend == "postgres":
            assert current(await calc.get_monthly_comparison(months=3), "net") == D("5200")


async def test_drilldown_totals_match_the_cards(db_engine):
    backend, engine, today = db_engine
    async with calc_for(engine) as calc:
        card = await calc.get_monthly_spending(today.year, today.month, respect_show_transactions=True)
        drill = await calc.get_monthly_metric_transactions(today.year, today.month, "spending",
                                                           respect_show_transactions=True)
        assert drill["total"] == card["total_spending"] == D("500")
        assert "TV returned" in {t["description"] for t in drill["transactions"]}  # still listed

        if backend == "postgres":
            comparison = await calc.get_monthly_comparison(months=3)

            async def comparison_drill(section, category_id=None):
                return await calc.get_monthly_comparison_drilldown(
                    year=today.year, month=today.month, section=section, category_id=category_id,
                    respect_show_transactions=True)

            assert (await comparison_drill("spending"))["total"] == current(comparison, "spending") == D("350")
            assert (await comparison_drill("rental_expense"))["total"] == current(comparison, "rental_expense")
            assert (await comparison_drill("rental_income"))["total"] == current(comparison, "rental_income")
            assert (await comparison_drill("income"))["total"] == current(comparison, "income")
            uncategorized = await comparison_drill("spending", "uncategorized")
            assert uncategorized["total"] == D("50") and uncategorized["count"] == 1
            electronics = next(r for r in next(s for s in comparison["sections"] if s["key"] == "spending")["rows"]
                               if r["category_name"] == "Electronics")
            refund_heavy = await comparison_drill("spending", electronics["category_id"])
            assert refund_heavy["count"] == 2 and refund_heavy["total"] == D("0") == electronics["values"][-1]


async def test_monthly_sankey_routes_the_ira_through_income(db_engine):
    _, engine, today = db_engine
    async with calc_for(engine) as calc:
        monthly = await calc.get_monthly_spending(today.year, today.month, respect_show_transactions=True)
        breakdown = await calc.get_monthly_contribution_breakdown(today.year, today.month)
        sources = await calc.get_monthly_income_sources(today.year, today.month, respect_show_transactions=True)
    assert breakdown == {"retirement": D("1100"), "employer_match": D("250"), "brokerage": D("0"),
                         "hysa": D("200"), "payroll_funded": D("500")}
    sankey = CalculationService.build_cash_flow_sankey(monthly, sources, breakdown)
    nodes = {n["id"]: D(n["amount"]) for n in sankey["nodes"]}
    links = {(link["source"], link["target"]): D(link["amount"]) for link in sankey["links"]}
    assert nodes["payroll"] == D("500")                 # only the TSP enters as payroll
    assert links[("income", "saved")] == D("800")       # IRA + HYSA come out of Income
    assert nodes["saved"] == D("1550")                  # 800 + 500 + 250 match
    assert nodes["saved:retirement"] == D("1100") and nodes["saved:hysa"] == D("200")
    assert "saved:other_savings" not in nodes
    inflow = sum(v for (s, t), v in links.items() if t == "saved")
    outflow = sum(v for (s, t), v in links.items() if s == "saved")
    assert inflow == outflow == nodes["saved"]


def test_sankey_accepts_an_older_breakdown_without_payroll_funded():
    """Without payroll_funded, every retirement contribution counts as payroll, as before."""
    monthly = {"total_income": D("5000"), "total_spending": D("1000"),
               "non_retirement_contributions": D("200"), "categories": []}
    sankey = CalculationService.build_cash_flow_sankey(
        monthly, [], {"retirement": D("500"), "employer_match": D("0"), "brokerage": D("0"), "hysa": D("200")})
    nodes = {n["id"]: D(n["amount"]) for n in sankey["nodes"]}
    assert nodes["payroll"] == D("500") and nodes["saved"] == D("700")
    assert "saved:other_savings" not in nodes


def test_annual_sankey_routes_the_ira_through_income():
    accounts = [
        {"is_retirement": True, "contributions_from_paycheck": True, "account_type": "investment",
         "contribution": D("6000"), "employer_match": D("3000")},
        {"is_retirement": True, "contributions_from_paycheck": False, "account_type": "investment",
         "contribution": D("7000"), "employer_match": D("0")},
        {"is_retirement": False, "contributions_from_paycheck": False, "account_type": "savings",
         "contribution": D("1000"), "employer_match": D("0")},
    ]
    breakdown = AnnualReportService.contribution_breakdown(accounts)
    assert breakdown["retirement"] == D("13000") and breakdown["payroll_funded"] == D("6000")
    report = {"accounts": accounts, "total_income": D("90000"), "total_spending": D("40000"),
              "categories": [], "income_sources": []}
    nodes = {n["id"]: D(n["amount"]) for n in AnnualReportService.cash_flow_sankey(report)["nodes"]}
    assert nodes["payroll"] == D("6000")
    assert nodes["surplus"] == D("90000") - D("40000") - D("8000")  # IRA + HYSA came out of Income


@pytest.mark.parametrize("rows, expected", [
    ([], "0"),
    ([("a", D("-100")), ("a", D("40"))], "60"),
    ([("a", D("-100")), ("a", D("400"))], "0"),           # refunds exceed purchases: adds 0
    ([("a", D("-100")), ("b", D("50"))], "100"),          # b nets positive, not subtracted
    ([(None, D("-30")), (None, D("20"))], "30"),          # uncategorized: money out only
    ([("a", D("-10")), (None, D("-5")), ("b", D("-1"))], "16"),
])
def test_spending_total(rows, expected):
    assert CalculationService.spending_total(rows) == D(expected)


# ---------------------------------------------------------------- the account setting

@pytest.fixture
def accounts_web(tmp_path):
    from app.routers.accounts import router

    engine, cleanup = make_database("sqlite", tmp_path)

    async def setup():
        async with async_sessionmaker(engine, expire_on_commit=False)() as db:
            tsp = Account(name="TSP", account_type=AccountType.INVESTMENT, is_retirement=True,
                          contributions_from_paycheck=True)
            db.add(tsp)
            await db.commit()
            return tsp.id

    account_id = asyncio.run(setup())
    app = FastAPI()
    app.include_router(router)

    async def override():
        async with async_sessionmaker(engine, expire_on_commit=False)() as db:
            yield db

    app.dependency_overrides[get_db] = override

    def saved():
        async def read():
            async with async_sessionmaker(engine)() as db:
                return (await db.get(Account, account_id)).contributions_from_paycheck
        return asyncio.run(read())

    yield TestClient(app), account_id, saved
    cleanup()


def form(**extra):
    return {"name": "TSP", "account_type": "investment", "asset_class": "other", "is_asset": "true",
            "is_active": "true", "is_retirement": "true", **extra}


def test_edit_form_shows_the_setting(accounts_web):
    web, account_id, _ = accounts_web
    page = web.get(f"/accounts/{account_id}/edit")
    assert page.status_code == 200
    assert 'name="contributions_from_paycheck_field"' in page.text
    checkbox = page.text[page.text.index('name="contributions_from_paycheck"'):].split("/>", 1)[0]
    assert "checked" in checkbox


def test_unticking_and_ticking_the_setting(accounts_web):
    web, account_id, saved = accounts_web
    assert web.put(f"/accounts/{account_id}", data=form(contributions_from_paycheck_field="1")).status_code == 200
    assert saved() is False
    response = web.put(f"/accounts/{account_id}",
                       data=form(contributions_from_paycheck_field="1", contributions_from_paycheck="true"))
    assert response.status_code == 200
    assert saved() is True


def test_an_older_form_without_the_field_keeps_the_setting(accounts_web):
    """An edit form opened before the deploy has no checkbox: saving it must not untick the TSP."""
    web, account_id, saved = accounts_web
    assert web.put(f"/accounts/{account_id}", data=form()).status_code == 200
    assert saved() is True


async def test_odd_rental_flag_combinations_still_agree(db_engine):
    """C-3: RE flags only choose the row, whatever the Income/Spending flags say."""
    backend, engine, today = db_engine
    async with async_sessionmaker(engine)() as db:
        checking = await db.scalar(select(Account).where(Account.name == "Checking"))
        # Income on + RE Expense: income (the RE flag doesn't apply to income).
        bonus = Category(name="Odd income", include_in_income=True, include_in_spending=False,
                         include_in_real_estate_expense=True)
        # Income and Spending on + RE Income: spending, like everywhere else.
        both = Category(name="Both flags", include_in_income=True, include_in_spending=True,
                        include_in_real_estate_income=True)
        db.add_all([bonus, both])
        await db.flush()
        db.add_all([
            Transaction(account_id=checking.id, date=today, amount=D("100"), description="Bonus",
                        category_id=bonus.id),
            Transaction(account_id=checking.id, date=today, amount=D("-40"), description="Odd",
                        category_id=both.id),
        ])
        await db.commit()
    async with calc_for(engine) as calc:
        monthly = await calc.get_monthly_spending(today.year, today.month, respect_show_transactions=True)
        assert monthly["total_income"] == D("7100") and monthly["total_spending"] == D("540")
        assert monthly["net"] == D("5760")
        if backend == "postgres":
            comparison = await calc.get_monthly_comparison(months=3)
            assert current(comparison, "income") == D("5100")
            assert current(comparison, "rental_income") == D("2000")
            assert current(comparison, "spending") == D("390")
            assert current(comparison, "net") == D("5760")


def test_sankey_fallback_with_payroll_funded_still_balances():
    """Inconsistent inputs (buckets larger than the contributions) take the fallback branch."""
    monthly = {"total_income": D("5000"), "total_spending": D("1000"),
               "non_retirement_contributions": D("100"), "categories": []}
    breakdown = {"retirement": D("900"), "employer_match": D("50"), "brokerage": D("300"),
                 "hysa": D("200"), "payroll_funded": D("400")}
    sankey = CalculationService.build_cash_flow_sankey(monthly, [], breakdown)
    nodes = {n["id"]: D(n["amount"]) for n in sankey["nodes"]}
    links = {(link["source"], link["target"]): D(link["amount"]) for link in sankey["links"]}
    inflow = sum(v for (s, t), v in links.items() if t == "saved")
    outflow = sum(v for (s, t), v in links.items() if s == "saved")
    assert inflow == outflow == nodes["saved"] == D("550")  # 100 + 400 payroll + 50 match


def test_merge_carries_the_paycheck_setting_over(tmp_path):
    from app.routers.accounts import merge_account

    engine, cleanup = make_database("sqlite", tmp_path)

    async def run():
        sessions = async_sessionmaker(engine, expire_on_commit=False)
        async with sessions() as db:
            source = Account(name="Old TSP", is_manual=True, account_type=AccountType.INVESTMENT,
                             is_retirement=True, contributions_from_paycheck=True)
            target = Account(name="TSP", is_manual=True, account_type=AccountType.INVESTMENT)
            db.add_all([source, target])
            await db.commit()
        async with sessions() as db:
            response = await merge_account(None, str(source.id), str(target.id), db)
            assert response.status_code == 303
        async with sessions() as db:
            return (await db.get(Account, target.id)).contributions_from_paycheck

    try:
        assert asyncio.run(run()) is True
    finally:
        cleanup()


def test_accounts_page_shows_the_badge_and_loads_the_form_script(accounts_web):
    web, account_id, _ = accounts_web
    page = web.get("/accounts")
    assert page.status_code == 200
    assert "Paycheck" in page.text
    assert "js/account-form.js" in page.text
    assert "data-account-form" in web.get(f"/accounts/{account_id}/edit").text


async def test_contribution_rows_and_their_drilldowns_agree(db_engine):
    """A retirement savings account counts as Retirement (as in the Sankey), and the
    Contributions (Personal) drilldown leaves out employer match, like the row."""
    backend, engine, today = db_engine
    if backend != "postgres":
        pytest.skip("Monthly Comparison uses date_trunc (Postgres only)")
    async with async_sessionmaker(engine)() as db:
        contribution = await db.scalar(select(Category).where(Category.name == "Contribution"))
        ret_savings = Account(name="Retirement savings", account_type=AccountType.SAVINGS,
                              institution="Bank", is_retirement=True, contributions_from_paycheck=True)
        db.add(ret_savings)
        await db.flush()
        db.add(Transaction(account_id=ret_savings.id, date=today, amount=D("100"),
                           description="Allotment", category_id=contribution.id))
        await db.commit()
    async with calc_for(engine) as calc:
        comparison = await calc.get_monthly_comparison(months=3)
        breakdown = await calc.get_monthly_contribution_breakdown(today.year, today.month)
        rows = {r["bucket"]: r["values"][-1]
                for r in next(s for s in comparison["sections"] if s["key"] == "contributions")["rows"]}
        assert rows == {"retirement": D("1200"), "non_retirement": D("0"), "hysa": D("200"),
                        "employer_match": D("250")}
        assert rows["retirement"] == breakdown["retirement"] and rows["hysa"] == breakdown["hysa"]

        async def drill(bucket):
            result = await calc.get_monthly_comparison_drilldown(
                year=today.year, month=today.month, section="contributions", bucket=bucket,
                respect_show_transactions=True)
            return result["total"]

        for bucket, value in rows.items():
            assert await drill(bucket) == value, bucket
        summary = {r["key"]: r for r in comparison["summary_rows"]}
        assert summary["contributions"]["drilldown_bucket"] == "personal"
        assert await drill("personal") == summary["contributions"]["values"][-1] == D("1400")
        assert await drill(None) == D("1650")  # an old link without a bucket: unchanged


async def test_a_retirement_savings_account_is_retirement_everywhere(db_engine):
    """Option A (12-25): retirement wins over savings in every grouping, so the
    Sankey, Monthly Comparison, Investments trend, dashboard chart and Planning agree."""
    from app.models import BalanceSnapshot
    from app.services.investments import InvestmentAnalyticsService
    from app.services.planning import PlanningService

    backend, engine, today = db_engine
    async with async_sessionmaker(engine)() as db:
        contribution = await db.scalar(select(Category).where(Category.name == "Contribution"))
        ret_savings = Account(name="Retirement savings", account_type=AccountType.SAVINGS,
                              institution="Bank", is_retirement=True, contributions_from_paycheck=True)
        db.add(ret_savings)
        await db.flush()
        db.add_all([
            Transaction(account_id=ret_savings.id, date=today, amount=D("100"),
                        description="Allotment", category_id=contribution.id),
            BalanceSnapshot(account_id=ret_savings.id, date=today, balance=D("3000")),
        ])
        await db.commit()

    # Scenario: TSP 500 + IRA 600 + this 100 are retirement; the HYSA's 200 is savings.
    async with calc_for(engine) as calc:
        breakdown = await calc.get_monthly_contribution_breakdown(today.year, today.month)
        assert (breakdown["retirement"], breakdown["hysa"]) == (D("1200"), D("200"))

        planning = PlanningService(calc.db)
        defaults = await planning.get_default_monthly_contributions(months=1)
        assert (defaults["retirement"], defaults["cash"]) == (D("1200.00"), D("200.00"))
        # Its balance goes in the same pot as its deposits.
        assert (await planning.get_starting_snapshot())["retirement"] == D("3000")

        if backend == "postgres":  # these three use date_trunc
            history = await calc.get_savings_investments_history(months=1)
            series = {s["name"]: s["data"][-1] for s in history["series"]}
            assert series["Retirement Contributions"] == D("1200")
            assert series["HYSA Savings"] == D("200")
            trend = await InvestmentAnalyticsService(calc.db)._build_monthly_flow_trend("all")
            point = trend["points"][-1]
            assert (point["retirement_contributions"], point["hysa_savings"]) == (1200.0, 200.0)
            rows = {r["bucket"]: r["values"][-1] for r in next(
                s for s in (await calc.get_monthly_comparison(months=3))["sections"]
                if s["key"] == "contributions")["rows"]}
            assert (rows["retirement"], rows["hysa"]) == (D("1200"), D("200"))
