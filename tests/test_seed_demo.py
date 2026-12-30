"""scripts/seed_demo.py: made-up demo data, only ever into an empty database."""
import asyncio
import importlib.util
from datetime import date
from pathlib import Path

import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import async_sessionmaker

from app.models import Account, Budget, Category, Holding, Property, PropertyTransaction, Transaction
from tests.seed_data import make_database

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "seed_demo.py"


def load_script(monkeypatch, engine):
    spec = importlib.util.spec_from_file_location("seed_demo", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    monkeypatch.setattr(module, "async_session_maker", async_sessionmaker(engine, expire_on_commit=False))
    monkeypatch.setattr(module, "local_today", lambda: date(2026, 12, 28))
    return module


async def count(engine, model, *where):
    async with async_sessionmaker(engine)() as db:
        return (await db.execute(select(func.count()).select_from(model).where(*where))).scalar()


@pytest.mark.parametrize("backend", ["sqlite", "postgres"])
def test_seeds_an_empty_database_once(backend, tmp_path, monkeypatch, capsys):
    engine, cleanup = make_database(backend, tmp_path)
    try:
        seed_demo = load_script(monkeypatch, engine)
        asyncio.run(seed_demo.main())
        assert "Demo data written" in capsys.readouterr().out

        counts = {model.__name__: asyncio.run(count(engine, model))
                  for model in (Account, Transaction, Holding, Property, PropertyTransaction, Budget)}
        assert counts["Account"] == 7 and counts["Property"] == 1 and counts["Holding"] == 6
        assert counts["Transaction"] > 400 and counts["PropertyTransaction"] >= 12 and counts["Budget"] == 6
        # Nothing dated in the future, and every row clearly demo data.
        assert asyncio.run(count(engine, Transaction, Transaction.date > date(2026, 12, 28))) == 0
        assert asyncio.run(count(engine, Transaction, ~Transaction.simplefin_id.like("demo-%"))) == 0

        # Rent links only rent rows; the checking side of a contribution is a transfer.
        async def linked_descriptions():
            async with async_sessionmaker(engine)() as db:
                return set((await db.execute(select(Transaction.description).join(
                    PropertyTransaction, PropertyTransaction.transaction_id == Transaction.id))).scalars())
        assert asyncio.run(linked_descriptions()) <= {"Tenant rent - Oak St", "ACE PLUMBING & HEATING"}
        assert asyncio.run(count(engine, Transaction, Transaction.description == "TRANSFER TO HARBOR INVESTING",
                                 ~Transaction.is_transfer)) == 0

        # Every category's flags are ones the totals can honor (C-13).
        async def conflicts():
            async with async_sessionmaker(engine)() as db:
                return {c.name: c.flag_conflicts(c.include_in_income, c.include_in_spending, c.investment_flow_type)
                        for c in (await db.execute(select(Category))).scalars()}
        assert not {name: p for name, p in asyncio.run(conflicts()).items() if p}

        # A second run refuses and writes nothing.
        with pytest.raises(SystemExit, match="already has accounts"):
            asyncio.run(seed_demo.main())
        assert asyncio.run(count(engine, Account)) == 7
    finally:
        cleanup()


def test_first_of_the_month_links_no_wrong_row(tmp_path, monkeypatch):
    engine, cleanup = make_database("sqlite", tmp_path)
    try:
        seed_demo = load_script(monkeypatch, engine)
        monkeypatch.setattr(seed_demo, "local_today", lambda: date(2026, 12, 1))
        asyncio.run(seed_demo.main())

        async def linked():
            async with async_sessionmaker(engine)() as db:
                return set((await db.execute(select(Transaction.description).join(
                    PropertyTransaction, PropertyTransaction.transaction_id == Transaction.id))).scalars())
        assert asyncio.run(linked()) <= {"Tenant rent - Oak St", "ACE PLUMBING & HEATING"}
    finally:
        cleanup()


def test_is_deterministic_for_a_day(tmp_path, monkeypatch):
    totals = []
    for run in ("a", "b"):
        (tmp_path / run).mkdir()
        engine, cleanup = make_database("sqlite", tmp_path / run)
        try:
            asyncio.run(load_script(monkeypatch, engine).main())

            async def total():
                async with async_sessionmaker(engine)() as db:
                    return (await db.execute(select(func.sum(Transaction.amount)))).scalar()
            totals.append(asyncio.run(total()))
        finally:
            cleanup()
    assert totals[0] == totals[1]
