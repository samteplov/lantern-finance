from datetime import date
import csv
import io
import logging
from datetime import datetime
from decimal import Decimal, InvalidOperation
from fastapi import APIRouter, Depends, Request, Form, UploadFile, File
from fastapi.responses import HTMLResponse, PlainTextResponse, RedirectResponse, Response
from app.config import get_settings
from app.services.data_export import EXPORT_BLOCK_BYTES, build_export
from app.version import BUILD, __version__
from fastapi.responses import StreamingResponse
from starlette.background import BackgroundTask
from app.services.job_status import load_statuses, record_job
from app.template_utils import Jinja2Templates
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from app.database import get_db
from app.flash import flash
from app.models import AppSettings, NetWorthHistory, RetirementBalanceHistory
from app.services.simplefin import SimpleFINClient, redact_secrets
from app.services.sync import TRANSFERS_FLAGGED_SETTING, SyncService, sync_error_summary
from app.services.calculations import CalculationService
from app.timeutils import (
    describe_utc_time,
    APP_TIMEZONE_SETTING,
    app_timezone_name,
    local_now,
    local_today,
    set_app_timezone,
    utcnow,
    valid_timezone,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/settings")
templates = Jinja2Templates(directory="app/templates")


async def get_setting(db: AsyncSession, key: str) -> str | None:
    result = await db.execute(
        select(AppSettings).where(AppSettings.key == key)
    )
    setting = result.scalar_one_or_none()
    return setting.value if setting else None


async def set_setting(db: AsyncSession, key: str, value: str) -> None:
    result = await db.execute(
        select(AppSettings).where(AppSettings.key == key)
    )
    setting = result.scalar_one_or_none()

    if setting:
        setting.value = value
    else:
        setting = AppSettings(key=key, value=value)
        db.add(setting)

    await db.commit()


def _normalize_header(name: str) -> str:
    return "".join(ch for ch in name.lower() if ch.isalnum())


def _get_field(row: dict, aliases: set[str]) -> str | None:
    for key, value in row.items():
        if key is None:
            continue
        if _normalize_header(key) in aliases:
            return value.strip() if isinstance(value, str) else value
    return None


_MAX_IMPORT_AMOUNT = Decimal("100000000000")  # $100B


def _parse_amount(raw: str | None) -> Decimal | None:
    if raw is None:
        return None
    value = raw.strip()
    if not value:
        return None

    negative = False
    if value.startswith("(") and value.endswith(")"):
        negative = True
        value = value[1:-1]

    value = value.replace("$", "").replace(",", "").replace(" ", "")
    if value.startswith("+"):
        value = value[1:]
    if value.startswith("-"):
        negative = True
        value = value[1:]

    if not value:
        return None

    try:
        amount = Decimal(value)
    except InvalidOperation:
        return None
    # Decimal() accepts "NaN" and "Infinity"; treat them like any other unreadable
    # value. The bound keeps derived totals (assets = net worth + liabilities)
    # inside the Numeric(14, 2) history columns.
    if not amount.is_finite() or amount >= _MAX_IMPORT_AMOUNT:
        return None

    amount = amount.quantize(Decimal("0.01"))
    return -amount if negative else amount


def _parse_date(raw: str | None) -> date | None:
    if raw is None:
        return None
    value = raw.strip()
    if not value:
        return None

    try:
        return date.fromisoformat(value)
    except ValueError:
        pass

    for fmt in ("%m/%d/%Y", "%m/%d/%y", "%Y/%m/%d", "%m-%d-%Y"):
        try:
            return datetime.strptime(value, fmt).date()
        except ValueError:
            continue
    return None


@router.get("/export")
async def export_everything(db: AsyncSession = Depends(get_db)):
    """ENG-7: every table as JSON and CSV, the receipt PDFs, and a manifest."""
    archive = await build_export(db)
    name = f"lantern-export-{local_now():%Y-%m-%d_%H%M}.zip"
    # Fixed-size blocks: a file object given to StreamingResponse is iterated
    # by lines, and a zip has a "line" every few hundred bytes.
    return StreamingResponse(
        iter(lambda: archive.read(EXPORT_BLOCK_BYTES), b""), media_type="application/zip",
        headers={"Content-Disposition": f'attachment; filename="{name}"', "Cache-Control": "no-store"},
        background=BackgroundTask(archive.close),
    )


@router.get("/", response_class=HTMLResponse)
async def settings_page(
    request: Request,
    db: AsyncSession = Depends(get_db),
):
    simplefin_configured = await get_setting(db, "simplefin_access_url") is not None
    last_sync = await get_setting(db, "last_sync_time")
    last_sync_error = await get_setting(db, "last_sync_error")
    last_sync_transfers = await get_setting(db, TRANSFERS_FLAGGED_SETTING)
    saved_timezone = await get_setting(db, APP_TIMEZONE_SETTING)
    if valid_timezone(saved_timezone) and saved_timezone != app_timezone_name():
        set_app_timezone(saved_timezone)  # e.g. saved by another process

    return templates.TemplateResponse(
        "settings/index.html",
        {
            "request": request,
            "simplefin_configured": simplefin_configured,
            "last_sync": describe_utc_time(last_sync),
            "last_sync_error": last_sync_error,
            # None for syncs from before this was recorded. isdecimal, not
            # isdigit: "²".isdigit() is True but int("²") raises.
            "last_sync_transfers": int(last_sync_transfers) if (last_sync_transfers or "").isdecimal() else None,
            "app_timezone": app_timezone_name(),
            "timezone_choices": timezone_choices(),
            "local_now": local_now(),
            "job_statuses": await load_statuses(db),
            "daily_jobs_hour": get_settings().daily_jobs_hour,
            "app_version": __version__,
            "app_build": BUILD,
        },
    )


COMMON_TIMEZONES = (
    "America/New_York", "America/Chicago", "America/Denver", "America/Phoenix",
    "America/Los_Angeles", "America/Anchorage", "Pacific/Honolulu", "UTC",
)


def timezone_choices() -> list[str]:
    """US zones first, then every other IANA zone."""
    from app.timeutils import known_timezones

    common = [z for z in COMMON_TIMEZONES if valid_timezone(z)]
    return common + sorted(z for z in known_timezones() if z not in common and "/" in z)


UNSET_TIMEZONE = "__unset__"


@router.post("/timezone")
async def save_timezone(
    request: Request,
    timezone: str = Form(""),
    db: AsyncSession = Depends(get_db),
):
    """The household's time zone (ROADMAP C-9): what "today" is and how bank
    timestamps become dates. Applies to new activity; stored dates are kept."""
    name = timezone.strip()
    if name == UNSET_TIMEZONE:
        # Back to the server's clock, the behaviour before C-9 (follow-up).
        await set_setting(db, APP_TIMEZONE_SETTING, "")
        set_app_timezone(None)
        flash(request, "Time zone cleared: using the server's clock.")
        return HTMLResponse(content="", headers={"HX-Refresh": "true"})
    if not valid_timezone(name):
        return PlainTextResponse("Choose a time zone from the list.", status_code=400)
    await set_setting(db, APP_TIMEZONE_SETTING, name)
    set_app_timezone(name)
    flash(request, f"Time zone set to {name}.")
    return HTMLResponse(content="", headers={"HX-Refresh": "true"})


@router.get("/simplefin/setup", response_class=HTMLResponse)
async def simplefin_setup_page(request: Request):
    return templates.TemplateResponse(
        "settings/simplefin_setup.html",
        {"request": request},
    )


@router.post("/simplefin/setup", response_class=HTMLResponse)
async def simplefin_setup(
    request: Request,
    db: AsyncSession = Depends(get_db),
    setup_token: str = Form(...),
):
    try:
        # Claim the access URL
        access_url = await SimpleFINClient.claim_access_url(setup_token)

        # Encrypt and store
        encrypted = SimpleFINClient.encrypt_credentials(access_url)
        await set_setting(db, "simplefin_access_url", encrypted)

        return templates.TemplateResponse(
            "settings/partials/setup_success.html",
            {"request": request},
        )
    except Exception as e:
        return templates.TemplateResponse(
            "settings/partials/setup_error.html",
            {"request": request, "error": redact_secrets(str(e))},
        )


@router.post("/sync", response_class=HTMLResponse)
async def trigger_sync(
    request: Request,
    db: AsyncSession = Depends(get_db),
):
    try:
        # Get SimpleFIN credentials
        encrypted = await get_setting(db, "simplefin_access_url")
        if not encrypted:
            return templates.TemplateResponse(
                "settings/partials/sync_error.html",
                {"request": request, "error": "SimpleFIN not configured"},
            )

        access_url = SimpleFINClient.decrypt_credentials(encrypted)
        client = SimpleFINClient(access_url)
        sync_service = SyncService(db, client)

        stats = await sync_service.sync_all()
        summary = sync_error_summary(stats)
        # Accounts that synced are committed even when others failed, so their
        # new transfers are reported either way; a later sync never counts them.
        await set_setting(db, TRANSFERS_FLAGGED_SETTING, str(stats.get("transfers_flagged", 0)))
        await _refresh_today_net_worth(db)

        # ENG-5: a sync that imported some accounts still ran; one where every
        # account failed didn't (job_status.succeeded).
        await record_job(db, "sync", {"stats": stats, **({"error": summary} if summary else {})})
        if stats.get("accounts_failed", 0) > 0:
            await set_setting(db, "last_sync_error", summary)
            return templates.TemplateResponse(
                "settings/partials/sync_error.html",
                {"request": request, "error": summary, "stats": stats},
            )

        # Every account synced. SimpleFIN may still have reported a problem
        # (e.g. re-authentication needed); keep it visible as the last error.
        await set_setting(db, "last_sync_time", utcnow().isoformat())
        await set_setting(db, "last_sync_error", summary)

        return templates.TemplateResponse(
            "settings/partials/sync_success.html",
            {"request": request, "stats": stats},
        )
    except Exception as e:
        error = redact_secrets(str(e).strip() or e.__class__.__name__)
        await _record_sync_error(db, error)
        await record_job(db, "sync", {"error": error})
        return templates.TemplateResponse(
            "settings/partials/sync_error.html",
            {"request": request, "error": error},
        )


async def _record_sync_error(db: AsyncSession, error: str) -> None:
    """Store ``error`` as last_sync_error without letting that fail the response.

    If the sync's own commit failed, the session must be rolled back before it
    can write again; recording the error used to raise and turn the error
    message into a 500 (ROADMAP B-6).
    """
    try:
        await db.rollback()
        await set_setting(db, "last_sync_error", error[:2000])
    except Exception as exc:
        await db.rollback()
        logger.error("Could not record the sync error: %s", redact_secrets(str(exc)))


@router.post("/snapshot-net-worth", response_class=HTMLResponse)
async def snapshot_net_worth(
    request: Request,
    db: AsyncSession = Depends(get_db),
):
    """Take a snapshot of current net worth."""
    try:
        calc_service = CalculationService(db)
        result = await calc_service.calculate_and_save_net_worth(local_today())

        return templates.TemplateResponse(
            "settings/partials/snapshot_success.html",
            {
                "request": request,
                "net_worth": result.net_worth,
                "total_assets": result.total_assets,
                "total_liabilities": result.total_liabilities,
            },
        )
    except Exception as e:
        return templates.TemplateResponse(
            "settings/partials/snapshot_error.html",
            {"request": request, "error": str(e)},
        )


async def _refresh_today_net_worth(db: AsyncSession) -> None:
    """After Sync Now, rewrite today's balance snapshots and net worth (C-11),
    as the scheduled sync does. A failure here is logged, never shown as a
    failed sync: the transactions are already saved."""
    try:
        calc = CalculationService(db)
        today = local_today()
        await calc.snapshot_daily_account_balances(today)
        await calc.calculate_and_save_net_worth(today)
    except Exception as exc:  # noqa: BLE001
        logger.warning("Net worth refresh after sync failed: %s", redact_secrets(str(exc)))
        await db.rollback()


@router.post("/simplefin/disconnect")
async def disconnect_simplefin(
    request: Request,
    db: AsyncSession = Depends(get_db),
):
    result = await db.execute(
        select(AppSettings).where(AppSettings.key == "simplefin_access_url")
    )
    setting = result.scalar_one_or_none()
    if setting:
        await db.delete(setting)
        await db.commit()
        flash(request, "SimpleFIN disconnected.")

    return RedirectResponse(url="/settings", status_code=303)


@router.post("/run-scheduled-jobs", response_class=HTMLResponse)
async def run_scheduled_jobs_now(
    request: Request,
):
    try:
        from tasks.sync_tasks import run_daily_jobs

        # One task, in order: sync, prices, then the net-worth snapshot (C-11).
        # Three parallel tasks let the snapshot use pre-sync balances.
        task = run_daily_jobs.delay()

        return templates.TemplateResponse(
            "settings/partials/jobs_queued.html",
            {"request": request, "task_id": task.id},
        )
    except Exception as e:
        return templates.TemplateResponse(
            "settings/partials/jobs_queue_error.html",
            {"request": request, "error": redact_secrets(str(e).strip() or e.__class__.__name__)},
        )


MAX_IMPORT_FILE_SIZE = 5 * 1024 * 1024  # 5 MB, generous for a net worth history CSV


@router.post("/import-history", response_class=HTMLResponse)
async def import_history(
    request: Request,
    db: AsyncSession = Depends(get_db),
    file: UploadFile = File(...),
):
    # A non-numeric Content-Length used to raise in int() (B-22). The body read
    # below is checked against the limit too, so an unparseable header just
    # skips this early check.
    try:
        declared_length = int(request.headers.get("content-length", ""))
    except ValueError:
        declared_length = None
    if declared_length is not None and declared_length > MAX_IMPORT_FILE_SIZE:
        return templates.TemplateResponse(
            "settings/partials/import_history_error.html",
            {"request": request, "error": "CSV file is too large (max 5 MB)."},
        )

    if not (file.filename or "").lower().endswith(".csv"):
        return templates.TemplateResponse(
            "settings/partials/import_history_error.html",
            {"request": request, "error": "Please upload a .csv file."},
        )

    try:
        content = await file.read(MAX_IMPORT_FILE_SIZE + 1)
        if len(content) > MAX_IMPORT_FILE_SIZE:
            return templates.TemplateResponse(
                "settings/partials/import_history_error.html",
                {"request": request, "error": "CSV file is too large (max 5 MB)."},
            )
        text = content.decode("utf-8-sig")
    except UnicodeDecodeError:
        return templates.TemplateResponse(
            "settings/partials/import_history_error.html",
            {"request": request, "error": "CSV must be UTF-8 encoded."},
        )

    reader = csv.DictReader(io.StringIO(text))
    try:
        # Read up front: a malformed file (a field over the csv module's size
        # limit, a NUL byte) raised csv.Error mid-loop, a 500.
        fieldnames = reader.fieldnames
        rows = list(reader)
    except csv.Error as exc:
        return templates.TemplateResponse(
            "settings/partials/import_history_error.html",
            {"request": request, "error": f"The CSV file couldn't be read ({exc})."},
        )
    if not fieldnames:
        return templates.TemplateResponse(
            "settings/partials/import_history_error.html",
            {"request": request, "error": "CSV file is missing a header row."},
        )

    date_aliases = {"date", "snapshotdate", "day"}
    asset_aliases = {"totalassets", "assets", "assetstotal", "assettotal"}
    liability_aliases = {"totalliabilities", "liabilities", "debt", "totaldebt"}
    net_aliases = {"networth", "totalnetworth"}
    retirement_aliases = {"retirement", "retirementbalance", "totalretirement", "totalretirementbalance"}

    inserted = 0
    updated = 0
    retirement_inserted = 0
    retirement_updated = 0
    skipped = 0
    errors: list[str] = []

    for row_num, row in enumerate(rows, start=2):
        # A row with more cells than headers (trailing commas) puts the extras in
        # a list under the key None; that list used to crash .strip() (B-3).
        row.pop(None, None)
        if not any((value or "").strip() for value in row.values()):
            continue

        row_date = _parse_date(_get_field(row, date_aliases))
        if row_date is None:
            skipped += 1
            errors.append(f"Row {row_num}: invalid or missing date.")
            continue

        assets = _parse_amount(_get_field(row, asset_aliases))
        liabilities = _parse_amount(_get_field(row, liability_aliases))
        net_worth = _parse_amount(_get_field(row, net_aliases))
        retirement_balance = _parse_amount(_get_field(row, retirement_aliases))

        if liabilities is not None:
            liabilities = abs(liabilities)

        if assets is None and liabilities is not None and net_worth is not None:
            assets = net_worth + liabilities
        if liabilities is None and assets is not None and net_worth is not None:
            liabilities = assets - net_worth
        if net_worth is None and assets is not None and liabilities is not None:
            net_worth = assets - liabilities

        if assets is None or liabilities is None or net_worth is None:
            skipped += 1
            errors.append(
                f"Row {row_num}: requires date plus at least two of assets/liabilities/net worth."
            )
            continue

        existing_nw_result = await db.execute(
            select(NetWorthHistory).where(NetWorthHistory.date == row_date)
        )
        existing_nw = existing_nw_result.scalar_one_or_none()
        if existing_nw:
            existing_nw.total_assets = assets
            existing_nw.total_liabilities = abs(liabilities)
            existing_nw.net_worth = net_worth
            updated += 1
        else:
            db.add(
                NetWorthHistory(
                    date=row_date,
                    total_assets=assets,
                    total_liabilities=abs(liabilities),
                    net_worth=net_worth,
                )
            )
            inserted += 1

        if retirement_balance is not None:
            existing_ret_result = await db.execute(
                select(RetirementBalanceHistory).where(RetirementBalanceHistory.date == row_date)
            )
            existing_ret = existing_ret_result.scalar_one_or_none()
            if existing_ret:
                existing_ret.balance = retirement_balance
                retirement_updated += 1
            else:
                db.add(
                    RetirementBalanceHistory(
                        date=row_date,
                        balance=retirement_balance,
                    )
                )
                retirement_inserted += 1

    await db.commit()

    if inserted == 0 and updated == 0 and retirement_inserted == 0 and retirement_updated == 0:
        return templates.TemplateResponse(
            "settings/partials/import_history_error.html",
            {
                "request": request,
                "error": "No valid rows were imported.",
                "errors": errors[:8],
            },
        )

    return templates.TemplateResponse(
        "settings/partials/import_history_success.html",
        {
            "request": request,
            "inserted": inserted,
            "updated": updated,
            "retirement_inserted": retirement_inserted,
            "retirement_updated": retirement_updated,
            "skipped": skipped,
            "errors": errors[:8],
        },
    )
