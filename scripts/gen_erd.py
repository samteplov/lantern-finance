"""Write the database diagram in docs/database.md from the SQLAlchemy models.

    python scripts/gen_erd.py          # rewrite the diagram
    python scripts/gen_erd.py --check  # exit 1 if it's out of date

The models (app/models) are the source; tests/test_database_doc.py fails when
the diagram doesn't match them, so a model change comes with a regenerated doc.
Everything between the BEGIN/END markers is replaced.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.config import Settings  # noqa: E402

# Only the table definitions are needed: never read .env (as tests/conftest.py).
Settings.model_config["env_file"] = None

import app.models  # noqa: E402,F401 (registers every table)
from app.database import Base  # noqa: E402

DOC = Path(__file__).resolve().parent.parent / "docs" / "database.md"
BEGIN = "<!-- BEGIN GENERATED ERD (scripts/gen_erd.py) -->"
END = "<!-- END GENERATED ERD -->"


def _type(column) -> str:
    try:
        name = column.type.python_type.__name__
    except NotImplementedError:
        name = type(column.type).__name__
    return {"UUID": "uuid", "Decimal": "decimal", "datetime": "datetime", "date": "date", "str": "string",
            "int": "int", "bool": "bool", "bytes": "bytes", "float": "float", "dict": "json",
            "list": "json"}.get(name, name.lower())


def diagram() -> str:
    lines = ["```mermaid", "erDiagram"]
    tables = sorted(Base.metadata.tables.values(), key=lambda t: t.name)
    for table in tables:
        for fk in sorted(table.foreign_keys, key=lambda f: (f.column.table.name, f.parent.name)):
            # Each row points at one parent (or none, when the column is nullable);
            # a parent has any number of rows.
            parent = "|o" if fk.parent.nullable else "||"
            lines.append(f"    {fk.column.table.name} {parent}--o{{ {table.name} : {fk.parent.name}")
    for table in tables:
        lines.append(f"    {table.name} {{")
        for column in table.columns:
            keys = [k for k, on in (("PK", column.primary_key), ("FK", bool(column.foreign_keys))) if on]
            unique = " \"unique\"" if column.unique else ""
            lines.append(f"        {_type(column)} {column.name}{' ' + ','.join(keys) if keys else ''}{unique}")
        lines.append("    }")
    lines.append("```")
    return "\n".join(lines)


def render(text: str) -> str:
    head, rest = text.split(BEGIN, 1)
    _, tail = rest.split(END, 1)
    return f"{head}{BEGIN}\n{diagram()}\n{END}{tail}"


if __name__ == "__main__":
    current = DOC.read_text()
    wanted = render(current)
    if "--check" in sys.argv:
        sys.exit(0 if current == wanted else 1)
    DOC.write_text(wanted)
    print(f"Wrote {DOC}")
