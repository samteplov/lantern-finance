"""Shared state for the CalculationService mixins: the session and per-instance caches.

Part of CalculationService (app/services/calculations.py), ROADMAP ENG-9.
"""
from sqlalchemy.ext.asyncio import AsyncSession

from app.services.category_rollup import CategoryTree


class CalculationBase:
    def __init__(self, db: AsyncSession):
        self.db = db
        self._property_equity: dict | None = None

    async def _category_tree(self) -> CategoryTree:
        """Categories and their parents, loaded once per service (C-18)."""
        if getattr(self, "_tree", None) is None:
            self._tree = await CategoryTree.load(self.db)
        return self._tree
