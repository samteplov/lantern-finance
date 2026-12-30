"""Subcategories roll up into their parent (ROADMAP C-18).

Totals don't move: each category is still netted and floored on its own (per
month), exactly as before, and only then added into its top-level parent. So a
refund in "Food > Groceries" can't offset "Food > Restaurants", and Income,
Spending and Net are what they were; only which row a category's amount shows
under changes. A rolled-up row carries its subcategories in "children".

Nesting is at most two levels (the Categories routes refuse deeper), but `top`
walks any chain, with a guard against cycles, in case older data has one.
"""
from dataclasses import dataclass
from decimal import Decimal

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Category

UNCATEGORIZED_KEYS = {None, "", "uncategorized"}


def category_and_children(category_id):
    """SQL condition: the transaction is in this category or under it, down to
    grandchildren (what a rolled-up row adds up). New data nests two levels at
    most; the third covers older data from before deeper nesting was refused."""
    from app.models import Transaction

    children = select(Category.id).where(Category.parent_id == category_id)
    return Transaction.category_id.in_(
        select(Category.id).where(or_(Category.id == category_id,
                                      Category.parent_id == category_id,
                                      Category.parent_id.in_(children)))
    )


@dataclass(frozen=True)
class _Node:
    name: str
    color: str | None
    parent: str | None
    spending: bool = True  # Include in spending


class CategoryTree:
    def __init__(self, nodes: dict[str, _Node]):
        self.nodes = nodes

    @classmethod
    async def load(cls, db: AsyncSession) -> "CategoryTree":
        rows = await db.execute(select(Category.id, Category.name, Category.color, Category.parent_id,
                                       Category.include_in_spending))
        return cls({str(cid): _Node(name, color, str(parent) if parent else None, bool(spending))
                    for cid, name, color, parent, spending in rows})

    def top(self, category_id) -> str | None:
        """The top-level ancestor's id (as a string), or the id itself."""
        if category_id in UNCATEGORIZED_KEYS:
            return category_id
        key, seen = str(category_id), set()
        while key in self.nodes and self.nodes[key].parent and key not in seen:
            seen.add(key)
            if self.nodes[key].parent not in self.nodes:
                break
            key = self.nodes[key].parent
        return key

    def has_children(self) -> bool:
        return any(node.parent for node in self.nodes.values())


def _add(a, b):
    if isinstance(a, list):
        return [x + y for x, y in zip(a, b)]
    return a + b


def _zero(value):
    if isinstance(value, list):
        return [Decimal("0")] * len(value)
    return Decimal("0")


def roll_up(rows: list[dict], tree: CategoryTree, *, id_key="id", name_key="name",
            color_key: str | None = "color", sum_keys=("amount",)) -> list[dict]:
    """Merge subcategory rows into their top-level parent's row.

    `rows` are already-netted per-category rows (dicts). A parent with no row of
    its own gets one. Each merged row gets "children" (its subcategories' rows,
    largest first by the first sum key); rows without subcategories are returned
    as they were, so callers that don't show children see no change. The caller
    re-sorts the result.
    """
    if not tree.has_children():
        return rows
    out: dict[str, dict] = {}
    order: list[str] = []
    for row in rows:
        own = row[id_key]
        top = tree.top(own)
        if top == (str(own) if own not in UNCATEGORIZED_KEYS else own):
            key = str(own)
            if key in out:  # the parent row was created by a child seen first
                for k in sum_keys:
                    out[key][k] = _add(out[key][k], row[k])
                out[key].update({k: v for k, v in row.items() if k not in sum_keys and k != id_key})
            else:
                out[key] = dict(row)
                order.append(key)
            continue
        parent = out.get(top)
        if parent is None:
            node = tree.nodes[top]
            parent = {id_key: type(own)(top) if not isinstance(own, str) else top, name_key: node.name}
            if color_key:
                parent[color_key] = node.color or "#6B7280"
            for k in sum_keys:
                parent[k] = _zero(row[k])
            out[top] = parent
            order.append(top)
        for k in sum_keys:
            parent[k] = _add(parent[k], row[k])
        parent.setdefault("children", []).append(row)
    first = sum_keys[0]

    def size(row):
        value = row[first]
        return sum(value, Decimal("0")) if isinstance(value, list) else value
    for row in out.values():
        if "children" in row:
            row["children"].sort(key=size, reverse=True)
    return [out[key] for key in order]


def ancestors(tree: CategoryTree, category_id) -> list[str]:
    """Parent, grandparent, … of a category (ids as strings), nearest first."""
    chain, key, seen = [], str(category_id), set()
    while key in tree.nodes and tree.nodes[key].parent and key not in seen:
        seen.add(key)
        key = tree.nodes[key].parent
        chain.append(key)
    return chain


def budget_actuals(budget_category_ids, actual_by_category: dict, tree: CategoryTree) -> dict:
    """Budget actuals with subcategories rolled up (C-18).

    - A budget's actual is its category's spending plus its subcategories'
      that count as spending (Include in spending on: a contribution
      subcategory isn't spending). A subcategory with its own budget still
      counts in its parent's too: the parent's budget is the umbrella.
    - total_actual counts each category's spending once, for every category a
      budget covers, so a budgeted parent and child aren't counted twice.
    - total_budget leaves out budgets inside a budgeted parent, for the same reason.
    Without subcategories this is exactly the old per-category arithmetic.
    `actual_by_category` maps category id (UUID or str) to its netted spending.
    """
    actual = {str(k): v for k, v in actual_by_category.items()}
    budgeted = {str(c) for c in budget_category_ids}
    def spending(key):
        node = tree.nodes.get(key)
        return node is None or node.spending

    per_budget = {}
    for cid in budgeted:
        per_budget[cid] = sum(
            (amount for key, amount in actual.items()
             if key == cid or (spending(key) and cid in ancestors(tree, key))),
            Decimal("0"))
    covered = {key for key in actual
               if key in budgeted or (spending(key) and any(a in budgeted for a in ancestors(tree, key)))}
    nested = {cid for cid in budgeted if any(a in budgeted for a in ancestors(tree, cid))}
    return {
        "per_budget": per_budget,
        "covered": covered,
        "nested": nested,
        "total_actual": sum((actual[key] for key in covered), Decimal("0")),
    }
