"""Export everything (ROADMAP ENG-7): one zip with every table, the receipts.

Inside the zip:
- ``data/<table>.json``: every row, lossless (amounts as exact decimal strings,
  dates and times as ISO 8601, ids as strings). For re-importing elsewhere.
- ``csv/<table>.csv``: the same rows for spreadsheets. Text that a spreadsheet
  would run as a formula is prefixed with ``'`` (as the Transactions export does).
- ``receipts/<property>/<transaction>/<receipt id>-<filename>``: the uploaded PDFs.
- ``manifest.json``: when it was made, the app version, the database migration
  revision and the row count of each table.

Left out: the stored SimpleFIN access URL (a bank credential, encrypted with this
server's key and useless elsewhere) and the receipts' bytes inside the tables
(they're the files under receipts/).

Tables are read one after another, so a sync running at the same moment can
leave the export a few rows out of step between tables; export when nothing
is syncing for an exact snapshot (the pg_dump backups are always consistent).
"""
import asyncio
import csv
import io
import json
import re
import tempfile
import zipfile
from datetime import date, datetime
from decimal import Decimal
from uuid import UUID

from sqlalchemy import LargeBinary, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.csv_utils import spreadsheet_text
from app.database import Base
from app.models import PropertyTransaction
from app.timeutils import utcnow
from app.version import __version__

SECRET_SETTINGS = {"simplefin_access_url"}
EXPORT_BLOCK_BYTES = 64 * 1024
_UNSAFE = re.compile(r"[^A-Za-z0-9._-]+")


def _plain(value):
    if isinstance(value, Decimal):
        return format(value, "f")
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, UUID):
        return str(value)
    if hasattr(value, "value") and not isinstance(value, (str, int, float, bool)):
        return value.value  # Enum
    return value


def _cell(value):
    """Only text is guarded: an amount like -84.12 must stay a number."""
    if value is None:
        return ""
    if isinstance(value, str):
        return spreadsheet_text(value)
    return _plain(value)


def _safe_name(name: str) -> str:
    return (_UNSAFE.sub("_", name or "receipt").strip("._") or "receipt")[:120]


async def _revision(db: AsyncSession) -> str | None:
    try:
        return (await db.execute(text("SELECT version_num FROM alembic_version"))).scalar()
    except Exception:
        await db.rollback()
        return None


def _write_table(archive: zipfile.ZipFile, name: str, names: list[str], rows) -> None:
    archive.writestr(f"data/{name}.json",
                     json.dumps([{k: _plain(r[k]) for k in names} for r in rows], indent=1))
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(names)
    writer.writerows([_cell(r[k]) for k in names] for r in rows)
    archive.writestr(f"csv/{name}.csv", buffer.getvalue())


async def build_export(db: AsyncSession):
    """The zip, as a file positioned at its start (spooled to disk past 20 MB)."""
    out = tempfile.SpooledTemporaryFile(max_size=20 * 1024 * 1024)
    counts = {}
    receipts = 0
    with zipfile.ZipFile(out, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for table in Base.metadata.sorted_tables:
            columns = [c for c in table.columns if not isinstance(c.type, LargeBinary)]
            rows = (await db.execute(select(*columns))).mappings().all()
            if table.name == "app_settings":
                rows = [r for r in rows if r["key"] not in SECRET_SETTINGS]
            counts[table.name] = len(rows)
            # Serialising and compressing is CPU work: off the event loop, so
            # the rest of the app keeps answering during a big export.
            await asyncio.to_thread(_write_table, archive, table.name,
                                    [c.name for c in columns], rows)
            del rows
        receipt_table = Base.metadata.tables.get("property_receipts")
        if receipt_table is not None:
            # One at a time, so a large receipt history isn't all in memory at once.
            ids = (await db.execute(select(receipt_table.c.id))).scalars().all()
            for receipt_id in ids:
                row = (await db.execute(
                    select(receipt_table).where(receipt_table.c.id == receipt_id))).mappings().one()
                property_id = (await db.execute(
                    select(PropertyTransaction.property_id)
                    .where(PropertyTransaction.transaction_id == row["transaction_id"]))).scalar() or "unassigned"
                await asyncio.to_thread(
                    archive.writestr,
                    f"receipts/{_plain(property_id)}/{_plain(row['transaction_id'])}/"
                    f"{_plain(receipt_id)}-{_safe_name(row['filename'])}",
                    row["content"] or b"")
                receipts += 1
        manifest = {
            "created_at_utc": utcnow().isoformat(),
            "app_version": __version__,
            "migration_revision": await _revision(db),
            "tables": counts,
            "receipt_files": receipts,
            "left_out": ["app_settings.simplefin_access_url (an encrypted bank credential)",
                         "property_receipts.content (the files are under receipts/)"],
        }
        archive.writestr("manifest.json", json.dumps(manifest, indent=2))
    out.seek(0)
    return out
