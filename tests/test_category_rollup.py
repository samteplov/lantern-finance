"""Subcategories roll up into their parent (ROADMAP C-18)."""
import uuid
from decimal import Decimal

import pytest

from app.models import Category, Transaction
from app.services.annual_reports import AnnualReportService
from app.services.calculations import CalculationService
from app.services.category_rollup import CategoryTree, _Node, budget_actuals, roll_up
from tests.seed_data import IDS
from tests.test_page_smoke import TODAY, client, smoke_app  # noqa: F401 (fixtures)
from tests.test_ui_bugs_v02 import _dialect, with_db

D = Decimal


def tree(**parents):
    """tree(child="parent", parent=None): names double as ids."""
    return CategoryTree({key: _Node(key.title(), "#000", parent) for key, parent in parents.items()})


# ---- the helpers

def test_roll_up_adds_children_after_netting_and_keeps_others():
    t = tree(food=None, dining="food", takeout="food", rent=None)
    rows = [
        {"id": "dining", "name": "Dining", "color": "#1", "amount": D("40")},
        {"id": "rent", "name": "Rent", "color": "#2", "amount": D("900")},
        {"id": "takeout", "name": "Takeout", "color": "#3", "amount": D("0")},  # refunds floored already
        {"id": None, "name": "Uncategorized", "color": "#9", "amount": D("5")},
    ]
    out = {row["id"]: row for row in roll_up(rows, t)}
    # Food had no row of its own: it gets one, from the tree.
    assert out["food"]["amount"] == D("40") and out["food"]["name"] == "Food"
    assert [c["id"] for c in out["food"]["children"]] == ["dining", "takeout"]
    assert "children" not in out["rent"] and out[None]["amount"] == D("5")
    # Nothing added or lost: the rolled rows sum to the leaves.
    assert sum(r["amount"] for r in out.values()) == sum(r["amount"] for r in rows)


def test_roll_up_parent_row_seen_after_its_child_and_list_values():
    t = tree(food=None, dining="food")
    rows = [
        {"category_id": "dining", "category_name": "Dining", "values": [D("1"), D("2")]},
        {"category_id": "food", "category_name": "Food", "values": [D("10"), D("0")]},
    ]
    (food,) = roll_up(rows, t, id_key="category_id", name_key="category_name", color_key=None,
                      sum_keys=("values",))
    assert food["values"] == [D("11"), D("2")] and food["category_name"] == "Food"
    assert [c["category_id"] for c in food["children"]] == ["dining"]


def test_roll_up_without_subcategories_returns_rows_unchanged():
    rows = [{"id": "a", "name": "A", "color": None, "amount": D("1")}]
    assert roll_up(rows, tree(a=None)) is rows


def test_roll_up_survives_a_parent_cycle():
    t = tree(a="b", b="a")
    assert t.top("a") in {"a", "b"}
    assert sum(r["amount"] for r in roll_up([{"id": "a", "name": "A", "color": None, "amount": D("3")}], t)) == D("3")


def test_budget_actuals_include_children_and_count_each_category_once():
    t = tree(food=None, dining="food", takeout="food", rent=None)
    actual = {"food": D("10"), "dining": D("40"), "takeout": D("5"), "rent": D("900")}
    only_parent = budget_actuals(["food"], actual, t)
    assert only_parent["per_budget"]["food"] == D("55")
    assert only_parent["covered"] == {"food", "dining", "takeout"}
    assert only_parent["total_actual"] == D("55")
    both = budget_actuals(["food", "dining"], actual, t)
    assert both["per_budget"] == {"food": D("55"), "dining": D("40")}
    assert both["total_actual"] == D("55")  # dining isn't counted twice
    assert both["nested"] == {"dining"}
    # No subcategories: the old per-category arithmetic.
    flat = budget_actuals(["rent"], actual, tree(rent=None, food=None))
    assert flat["per_budget"] == {"rent": D("900")} and flat["total_actual"] == D("900")


# ---- through the app

def _add_family(client):  # noqa: F811
    """Food (no transactions of its own) > Dining -40 and Takeout +15 (a refund
    alone), and Produce (seeded under Groceries) -30, all this month."""
    async def add(db):
        food = Category(name="Food")
        db.add(food)
        await db.flush()
        dining = Category(name="Dining", parent_id=food.id)
        takeout = Category(name="Takeout", parent_id=food.id, include_in_income=False)
        db.add_all([dining, takeout])
        await db.flush()
        for n, (cat, amount) in enumerate([(dining.id, "-40.00"), (takeout.id, "15.00"),
                                           (IDS["subcat"], "-30.00")]):
            db.add(Transaction(account_id=IDS["checking"], simplefin_id=f"c18-{n}", date=TODAY,
                               amount=D(amount), description=f"c18 {n}", category_id=cat))
        await db.commit()
        return str(food.id), str(dining.id), str(takeout.id)
    return with_db(client, add)


@pytest.fixture(scope="module")
def family(client):  # noqa: F811
    return _add_family(client)


def test_monthly_spending_rolls_up_without_moving_the_total(client, family):  # noqa: F811
    food, dining, _ = family

    async def run(db):
        return await CalculationService(db).get_monthly_spending(TODAY.year, TODAY.month)
    monthly = with_db(client, run)
    rows = {row["id"]: row for row in monthly["categories"]}
    groceries = rows[str(IDS["groceries"])]
    assert groceries["amount"] == D("94.12")  # 84.12 - 20 refund, + 30 Produce
    assert [c["name"] for c in groceries["children"]] == ["Produce"]
    # Takeout's refund doesn't offset Dining: each nets on its own first.
    assert rows[food]["amount"] == D("40")
    assert str(IDS["subcat"]) not in rows and dining not in rows
    leaves = groceries["amount"] - D("30") + D("30")  # Groceries itself + Produce
    assert monthly["total_spending"] == sum(r["amount"] for r in monthly["categories"])
    assert leaves == D("94.12")


def test_reports_and_categories_pages_show_subcategories(client, family):  # noqa: F811
    page = client.get(f"/reports?period={TODAY:%Y-%m}").text
    assert "&#8627; Produce" in page and "&#8627; Dining" in page
    categories = client.get("/categories").text
    assert "Counted differently from Food" in categories  # Takeout's income flag differs
    assert "Counted differently from Groceries" not in categories


def test_budget_on_parent_includes_subcategories(client, family):  # noqa: F811
    page = client.get(f"/budgets/?period={TODAY:%Y-%m}").text
    assert "Includes Produce" in page
    assert "$94.12" in page

    async def run(db):
        return await CalculationService(db).get_budget_snapshot(TODAY.year, TODAY.month)
    snapshot = with_db(client, run)
    assert snapshot["total_actual"] == D("94.12") and snapshot["total_budget"] == D("600.00")


def test_annual_report_and_drilldown_roll_up(client, family):  # noqa: F811
    food, dining, _ = family

    async def run(db):
        service = AnnualReportService(db)
        report = await service.get_report(TODAY.year, today=TODAY)
        drill = await service.get_drilldown(TODAY.year, "spending", category_id=uuid.UUID(food))
        return report, drill
    report, drill = with_db(client, run)
    rows = {row["id"]: row for row in report["categories"]}
    assert rows[food]["amount"] >= D("40")
    assert {c["id"] for c in rows[food]["children"]} >= {dining}
    assert report["total_spending"] == sum(r["amount"] for r in report["categories"])
    descriptions = {t["description"] for t in drill["transactions"]}
    assert {"c18 0", "c18 1"} <= descriptions


def test_monthly_comparison_rolls_up_and_drills_into_children(client, family):  # noqa: F811
    if with_db(client, _dialect) != "postgresql":
        pytest.skip("Monthly Comparison uses date_trunc (Postgres only)")
    food, dining, _ = family

    async def run(db):
        service = CalculationService(db)
        matrix = await service.get_monthly_comparison(months=3)
        drill = await service.get_monthly_comparison_drilldown(TODAY.year, TODAY.month, "spending",
                                                              category_id=food)
        return matrix, drill
    matrix, drill = with_db(client, run)
    spending = next(s for s in matrix["sections"] if s["key"] == "spending")
    rows = {row["category_id"]: row for row in spending["rows"]}
    assert rows[food]["values"][-1] == D("40") and rows[food]["total"] == D("40")
    assert [c["category_id"] for c in rows[food]["children"]][0] == dining
    summary = next(r for r in matrix["summary_rows"] if r["key"] == "spending")
    assert summary["values"][-1] == sum(r["values"][-1] for r in spending["rows"])
    assert {t["description"] for t in drill["transactions"]} >= {"c18 0", "c18 1"}
    page = client.get("/reports/monthly-comparison").text
    assert "(with subcategories)" in page and "&#8627; Dining" in page


def test_budget_actuals_leave_out_non_spending_subcategories():
    t = CategoryTree({"save": _Node("Save", None, None), "brokerage": _Node("Brokerage", None, "save", False),
                      "fees": _Node("Fees", None, "save", True)})
    rolled = budget_actuals(["save"], {"save": D("5"), "brokerage": D("1000"), "fees": D("3")}, t)
    assert rolled["per_budget"]["save"] == D("8")
    assert rolled["covered"] == {"save", "fees"} and rolled["total_actual"] == D("8")


def test_parent_row_made_for_children_gets_a_colour():
    t = CategoryTree({"food": _Node("Food", None, None), "dining": _Node("Dining", "#1", "food")})
    (food,) = roll_up([{"id": "dining", "name": "Dining", "color": "#1", "amount": D("4")}], t)
    assert food["color"] == "#6B7280"


def test_drilldown_condition_reaches_grandchildren_of_older_data(client):  # noqa: F811
    from sqlalchemy import select

    from app.services.category_rollup import category_and_children

    async def run(db):
        top = Category(name="Top C18")
        db.add(top)
        await db.flush()
        mid = Category(name="Mid C18", parent_id=top.id)
        db.add(mid)
        await db.flush()
        low = Category(name="Low C18", parent_id=mid.id)  # as older data could have
        db.add(low)
        await db.flush()
        txn = Transaction(account_id=IDS["checking"], simplefin_id="c18-deep", date=TODAY,
                          amount=D("-1"), description="deep", category_id=low.id)
        db.add(txn)
        await db.commit()
        found = (await db.execute(select(Transaction.id).where(category_and_children(top.id)))).scalars().all()
        return txn.id in found
    assert with_db(client, run)
