"""UI-46 and UI-38 (approved 12-27): colour follows the sign. Display only.

UI-46: Monthly Comparison's spending drilldown showed purchases as green "+"
and refunds in red, the reverse of the dashboard drilldown.
UI-38: property equity and Plan's projected net worth were always green, even
underwater or negative.
"""
import re

from tests.seed_data import IDS
from tests.test_page_smoke import TODAY, client, smoke_app  # noqa: F401 (fixtures)


def row_for(html, description):
    return next(r for r in re.findall(r"<tr.*?</tr>", html, re.S) if description in r)


def test_ui46_spending_drilldown_purchase_is_red_refund_green(client):  # noqa: F811
    html = client.get(
        "/reports/monthly-comparison/drilldown",
        params={"year": TODAY.year, "month": TODAY.month, "section": "spending",
                "category_id": str(IDS["groceries"])},
    ).text
    purchase, refund = row_for(html, "Farmers Market"), row_for(html, "Market refund")
    assert "text-error" in purchase and "+$" not in purchase
    assert "text-success" in refund and "+$20.00" in refund


def test_ui38_underwater_equity_is_red(client, monkeypatch):  # noqa: F811
    from decimal import Decimal

    from app.services.property_valuation import PropertyValuationService

    real = PropertyValuationService.get_all_properties_with_equity

    async def underwater(self, *args, **kwargs):
        rows = await real(self, *args, **kwargs)
        for row in rows:
            row["equity"] = Decimal("-20000")
        return rows

    monkeypatch.setattr(PropertyValuationService, "get_all_properties_with_equity", underwater)
    html = client.get("/properties/").text
    assert re.search(r'stat-value text-error">-\$20,000', html)  # Total Equity
    assert re.search(r'font-semibold text-error">\s*-\$20,000', html)  # the property card


def test_ui38_negative_projected_net_worth_is_red(client, monkeypatch):  # noqa: F811
    from decimal import Decimal

    from app.services.planning import PlanningService

    real = PlanningService.build_projection

    async def negative(self, settings):
        result = await real(self, settings)
        result["summary"]["ending_net_worth"] = Decimal("-5000")
        return result

    monkeypatch.setattr(PlanningService, "build_projection", negative)
    html = client.get("/plan/").text
    assert re.search(r'text-error">-\$5,000', html)  # sign first since UI-12


def test_c8_holdings_page_flags_unpriced(client):  # noqa: F811
    import asyncio

    from sqlalchemy import update

    from app.database import get_db
    from app.models import Holding

    async def unprice():
        agen = client.app.dependency_overrides[get_db]()
        db = await agen.__anext__()
        await db.execute(update(Holding).where(Holding.id == IDS["holding_stock"]).values(last_price=None))
        await db.commit()
        await agen.aclose()

    asyncio.run(unprice())
    html = client.get(f"/holdings/account/{IDS['brokerage']}").text
    assert "1 unpriced" in html


def test_c21_top_card_nets_rental_refunds(client):  # noqa: F811
    """The Properties top card dropped refunds and rent reversals entirely."""
    import asyncio
    from decimal import Decimal

    from app.database import get_db
    from app.models import Account, Category, Transaction
    from sqlalchemy import select
    from app.services.calculations import CalculationService

    async def check():
        agen = client.app.dependency_overrides[get_db]()
        db = await agen.__anext__()
        calc = CalculationService(db)
        before = await calc.get_real_estate_cash_flow(TODAY.year, TODAY.month)
        expense_cat = await db.scalar(select(Category).where(Category.include_in_real_estate_expense == True))  # noqa: E712
        income_cat = await db.scalar(select(Category).where(Category.include_in_real_estate_income == True))  # noqa: E712
        account = await db.scalar(select(Account).where(Account.is_active == True))  # noqa: E712
        db.add_all([
            Transaction(account_id=account.id, date=TODAY, amount=Decimal("75"), description="Repair refund",
                        category_id=expense_cat.id),
            Transaction(account_id=account.id, date=TODAY, amount=Decimal("-200"), description="Rent reversal",
                        category_id=income_cat.id),
        ])
        await db.commit()
        after = await calc.get_real_estate_cash_flow(TODAY.year, TODAY.month)
        await agen.aclose()
        return before, after

    before, after = asyncio.run(check())
    assert after["total_expenses"] == before["total_expenses"] - 75
    assert after["total_income"] == before["total_income"] - 200
    assert after["net"] == before["net"] - 125
