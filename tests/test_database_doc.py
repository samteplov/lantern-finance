"""docs/database.md's diagram matches the models (scripts/gen_erd.py)."""
import importlib.util
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent


def load_generator():
    spec = importlib.util.spec_from_file_location("gen_erd", REPO / "scripts" / "gen_erd.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_diagram_is_up_to_date():
    gen = load_generator()
    current = gen.DOC.read_text()
    assert current == gen.render(current), "run: python scripts/gen_erd.py"


def test_diagram_lists_every_table_and_foreign_key():
    from app.database import Base

    gen = load_generator()
    text = gen.diagram()
    for table in Base.metadata.tables.values():
        assert f"    {table.name} {{" in text
        for fk in table.foreign_keys:
            parent = "|o" if fk.parent.nullable else "||"
            assert f"{fk.column.table.name} {parent}--o{{ {table.name} : {fk.parent.name}" in text
