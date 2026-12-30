"""ROADMAP C-14, C-15, C-19 (approved 12-26).

C-19: money out in an income category (a paycheck correction or reversal)
      nets against that category's income, floored at 0 per category per month.
C-15: the Annual Report floors each category per month and the year is the sum
      of its months, so the monthly rows add up to the annual totals.
C-14: Monthly Comparison's Avg and MoM Delta use completed months only; a new
      Total column sums every month shown.

Builds on the one-month scenario in test_totals_consistency (income 7,000,
spending 500, Net 5,700) and adds:
- a 300 salary correction this month, and a "Bonus" category whose only row
  this month is a 50 clawback (nets negative, so it adds 0, not -50);
- last month (when it's in the same year): a 200 Electronics purchase. This
  month Electronics nets +300 (a 400 refund), which under the old year-wide
  netting cancelled last month's purchase on the Annual Report.
"""
import re
from datetime import date, timedelta
from decimal import Decimal as D

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker

from app.models import Account, Category, Transaction
from app.services.annual_reports import AnnualReportService
from tests.test_totals_consistency import calc_for, current, db_engine  # noqa: F401 (fixture)
from tests.test_page_smoke import client, smoke_app  # noqa: F401 (fixtures)


def previous_month(day: date) -> date:
    return (day.replace(day=1) - timedelta(days=1)).replace(day=15)


async def add_corrections(engine, today):
    async with async_sessionmaker(engine)() as db:
        def by_name(model, name):
            return db.scalar(select(model).where(model.name == name))

        checking = await by_name(Account, "Checking")
        salary = await by_name(Category, "Salary")
        electronics = await by_name(Category, "Electronics")
        bonus = Category(name="Bonus", include_in_income=True, include_in_spending=False)
        db.add(bonus)
        await db.flush()
        rows = [
            Transaction(account_id=checking.id, date=today, amount=D("-300"),
                        description="Payroll correction", category_id=salary.id),
            Transaction(account_id=checking.id, date=today, amount=D("-50"),
                        description="Bonus clawback", category_id=bonus.id),
        ]
        last = previous_month(today)
        if last.year == today.year:
            rows.append(Transaction(account_id=checking.id, date=last, amount=D("-200"),
                                    description="Laptop", category_id=electronics.id))
        db.add_all(rows)
        await db.commit()
        return last.year == today.year


async def test_c19_income_corrections_net_on_every_page(db_engine):  # noqa: F811
    backend, engine, today = db_engine
    await add_corrections(engine, today)
    async with calc_for(engine) as calc:
        monthly = await calc.get_monthly_spending(today.year, today.month, respect_show_transactions=True)
        # 5,000 salary - 300 correction + 2,000 rent; the bonus clawback adds 0, not -50.
        assert monthly["total_income"] == D("6700")
        assert monthly["net"] == D("5400")

        sources = await calc.get_monthly_income_sources(today.year, today.month, respect_show_transactions=True)
        assert sum(s["amount"] for s in sources) == monthly["total_income"]
        assert "Bonus" not in {s["name"] for s in sources}

        drill = await calc.get_monthly_metric_transactions(today.year, today.month, "income",
                                                           respect_show_transactions=True)
        assert drill["total"] == monthly["total_income"]
        correction = next(t for t in drill["transactions"] if t["description"] == "Payroll correction")
        assert correction["signed_amount"] == D("-300")

        report = await AnnualReportService(calc.db).get_report(today.year, today=today)
        assert report["months"][today.month - 1]["income"] == D("6700")
        assert report["total_income"] == sum(m["income"] for m in report["months"])
        assert "Bonus" not in {s["name"] for s in report["income_sources"]}

        if backend == "postgres":
            comparison = await calc.get_monthly_comparison(months=3)
            assert current(comparison, "income") == D("4700")
            assert current(comparison, "income") + current(comparison, "rental_income") == D("6700")
            assert current(comparison, "net") == monthly["net"]
            mc_drill = await calc.get_monthly_comparison_drilldown(
                year=today.year, month=today.month, section="income", respect_show_transactions=True)
            assert mc_drill["total"] == D("4700")


async def test_c15_annual_months_add_up_to_the_year(db_engine):  # noqa: F811
    """Last year, so it runs in every month: a March purchase and an April refund."""
    _, engine, today = db_engine
    year = today.year - 1
    async with async_sessionmaker(engine)() as db:
        checking = await db.scalar(select(Account).where(Account.name == "Checking"))
        electronics = await db.scalar(select(Category).where(Category.name == "Electronics"))
        db.add_all([
            Transaction(account_id=checking.id, date=date(year, 3, 10), amount=D("-200"),
                        description="Laptop", category_id=electronics.id),
            Transaction(account_id=checking.id, date=date(year, 4, 10), amount=D("150"),
                        description="Laptop price adjustment", category_id=electronics.id),
        ])
        await db.commit()
    async with calc_for(engine) as calc:
        report = await AnnualReportService(calc.db).get_report(year, today=today)
        march = await calc.get_monthly_spending(year, 3, respect_show_transactions=True)
        april = await calc.get_monthly_spending(year, 4, respect_show_transactions=True)
        drill = await AnnualReportService(calc.db).get_drilldown(year, "spending", today=today)
    months = report["months"]
    # Each month matches the dashboard's Spending for that month...
    assert months[2]["spending"] == march["total_spending"] == D("200")
    assert months[3]["spending"] == april["total_spending"] == D("0")
    # ...and the year is their sum: April's refund no longer offsets March
    # (year-wide netting gave 50).
    assert report["total_spending"] == sum(m["spending"] for m in months) == D("200")
    assert [c["amount"] for c in report["categories"]] == [D("200")]
    # The drilldown lists both rows and reconciles with an adjustment.
    assert drill["total"] == D("200") and drill["adjustment"] == D("150")


async def test_c19_annual_drilldown_and_rental_income(db_engine):  # noqa: F811
    backend, engine, today = db_engine
    await add_corrections(engine, today)
    async with async_sessionmaker(engine)() as db:
        checking = await db.scalar(select(Account).where(Account.name == "Checking"))
        rent = await db.scalar(select(Category).where(Category.name == "Rent"))
        db.add(Transaction(account_id=checking.id, date=today, amount=D("-250"),
                           description="Rent refund to tenant", category_id=rent.id))
        await db.commit()
    async with calc_for(engine) as calc:
        monthly = await calc.get_monthly_spending(today.year, today.month, respect_show_transactions=True)
        assert monthly["total_income"] == D("6450")  # 4,700 salary + 1,750 rent
        drill = await AnnualReportService(calc.db).get_drilldown(today.year, "income", month=today.month,
                                                                 today=today)
        assert drill["total"] == D("6450")
        # The Bonus clawback (-50) shows but its category floors to 0.
        assert drill["adjustment"] == D("50")
        assert sum(t["effect"] for t in drill["transactions"]) + drill["adjustment"] == drill["total"]
        if backend == "postgres":
            comparison = await calc.get_monthly_comparison(months=3)
            assert current(comparison, "rental_income") == D("1750")
            mc = await calc.get_monthly_comparison_drilldown(
                year=today.year, month=today.month, section="rental_income", respect_show_transactions=True)
            assert mc["total"] == D("1750")
            income_rows = next(s for s in comparison["sections"] if s["key"] == "income")["rows"]
            assert "Bonus" not in {r["category_name"] for r in income_rows}  # all-zero row hidden


def test_c19_drilldown_shows_corrections_as_negative(client):  # noqa: F811
    from app.routers.reports import templates

    detail = {"metric": "income", "total": D("4000"), "count": 2, "transactions": [
        {"id": "a", "date": date(2026, 1, 5), "amount": D("4200"), "signed_amount": D("4200"),
         "description": "Payroll", "account_name": "Checking", "category_name": "Salary"},
        {"id": "b", "date": date(2026, 1, 6), "amount": D("200"), "signed_amount": D("-200"),
         "description": "Correction", "account_name": "Checking", "category_name": "Salary"},
    ]}
    html = templates.get_template("reports/partials/drilldown.html").render(
        drilldown=detail, month_label="January 2026", request=None)
    assert re.search(r'text-success">\s*\+\$4,200\.00', html)
    assert re.search(r'text-error">\s*-\$200\.00', html)


async def test_c14_avg_and_delta_use_completed_months(db_engine):  # noqa: F811
    backend, engine, today = db_engine
    if backend != "postgres":
        pytest.skip("Monthly Comparison uses date_trunc (Postgres only)")
    async with async_sessionmaker(engine)() as db:
        checking = await db.scalar(select(Account).where(Account.name == "Checking"))
        groceries = await db.scalar(select(Category).where(Category.name == "Groceries"))
        first = today.replace(day=1)
        two_back = (first - timedelta(days=40)).replace(day=10)
        one_back = (first - timedelta(days=5)).replace(day=10)
        db.add_all([
            Transaction(account_id=checking.id, date=two_back, amount=D("-100"), description="A",
                        category_id=groceries.id),
            Transaction(account_id=checking.id, date=one_back, amount=D("-160"), description="B",
                        category_id=groceries.id),
        ])
        await db.commit()
    async with calc_for(engine) as calc:
        comparison = await calc.get_monthly_comparison(months=3)
    assert [m["is_current"] for m in comparison["months"]] == [False, False, True]
    groceries_row = next(r for s in comparison["sections"] if s["key"] == "spending"
                         for r in s["rows"] if r["category_name"] == "Groceries")
    assert groceries_row["values"] == [D("100"), D("160"), D("300")]
    assert groceries_row["avg"] == D("130")      # (100 + 160) / 2, not including this month
    assert groceries_row["delta"] == D("60")     # last month vs the month before
    assert groceries_row["total"] == D("560")    # every month shown, this one included
    spending = next(r for r in comparison["summary_rows"] if r["key"] == "spending")
    assert spending["values"][-1] == D("350")    # groceries 300 + uncategorized 50
    assert spending["avg"] == D("130") and spending["delta"] == D("60")
    assert spending["total"] == sum(spending["values"])


def test_c14_page_shows_mtd_and_total(client, monkeypatch):  # noqa: F811
    from app.services.calculations import CalculationService

    row = {"key": "spending", "label": "Spending", "values": [D("10"), D("20"), D("5")],
           "avg": D("15"), "delta": D("10"), "total": D("35"),
           "drilldown_section": "spending", "drilldown_bucket": None}
    matrix = {"months": [{"year": 2026, "month": m, "label": f"M{m}", "is_current": m == 12}
                         for m in (10, 11, 12)],
              "summary_rows": [row], "sections": []}

    async def fake(self, months=12, **kwargs):
        return matrix

    monkeypatch.setattr(CalculationService, "get_monthly_comparison", fake)
    html = client.get("/reports/monthly-comparison").text
    headers = re.findall(r"<th[^>]*>(.*?)</th>", html, re.S)
    assert any("M12" in h and "MTD" in h for h in headers)
    assert not any("M11" in h and "MTD" in h for h in headers)
    assert [h.strip() for h in headers[-3:]] == ["Avg", "MoM Delta", "Total"]
    assert re.search(r'<td class="text-right font-semibold">\$35</td>', html)
