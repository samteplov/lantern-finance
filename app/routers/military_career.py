"""Career comparisons are versioned JSON documents in the existing settings store."""
import json
import uuid
from datetime import date

from fastapi import APIRouter, Depends, HTTPException, Request, Query
from fastapi.responses import HTMLResponse
from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.models import Account, AppSettings, BalanceSnapshot
from app.services.military_career import compare
from app.services.military_career_inputs import CareerInputs, GROUPS, SCENARIO_FIELDS, defaults
from app.services.planning import PlanningService
from app.services.military_pay import public_table
from app.template_utils import Jinja2Templates
from app.timeutils import local_today

router = APIRouter(prefix="/military-career", tags=["military-career"])
templates = Jinja2Templates(directory="app/templates")
KEY_PREFIX = "military_career_v1:"


async def starting_balances(db):
    snapshot = await PlanningService(db).get_starting_snapshot()
    result = await db.execute(
        select(Account.name, Account.is_manual, func.max(BalanceSnapshot.date).label("balance_date"))
        .outerjoin(BalanceSnapshot, Account.id == BalanceSnapshot.account_id)
        .where(Account.is_active == True)
        .group_by(Account.id, Account.name, Account.is_manual)
        .order_by(Account.name)
    )
    return {"as_of": str(local_today()), "values": {
        "liquid": float(snapshot["cash"] + snapshot["taxable"]),
        "brokerage": float(snapshot["taxable"]),
        "retirement": float(snapshot["retirement"]),
        "equity": float(snapshot["real_estate_equity"]),
        "debt": float(snapshot["liabilities"]),
    }, "accounts": [{"name": row.name, "manual": row.is_manual,
                       "date": str(row.balance_date) if row.balance_date else None} for row in result]}


@router.get("/", response_class=HTMLResponse)
async def index(request: Request, db: AsyncSession = Depends(get_db)):
    baseline = await starting_balances(db)
    return templates.TemplateResponse("military_career/index.html", {
        "request": request, "groups": GROUPS, "scenario_fields": SCENARIO_FIELDS,
        "initial": defaults(baseline["as_of"], baseline["values"]), "baseline": baseline, "pay_table": public_table(),
    })


@router.get("/baseline")
async def baseline(db: AsyncSession = Depends(get_db)):
    return await starting_balances(db)


@router.post("/calculate")
def calculate(inputs: CareerInputs, monthly: bool = Query(True)):
    # FastAPI runs this CPU-bound sync handler in its thread pool. The page asks
    # for monthly rows (?monthly=true) only in the Monthly details view.
    return compare(inputs, include_months=monthly)


@router.get("/saved")
async def saved(db: AsyncSession = Depends(get_db)):
    result = await db.execute(select(AppSettings).where(AppSettings.key.startswith(KEY_PREFIX))
                              .order_by(AppSettings.updated_at.desc()).limit(100))
    items = []
    for row in result.scalars():
        payload = json.loads(row.value)
        items.append({"id": row.key[len(KEY_PREFIX):], "name": payload["name"],
                      "as_of": payload["as_of"], "updated_at": row.updated_at.isoformat()})
    return items


@router.get("/saved/{comparison_id}")
async def load(comparison_id: uuid.UUID, db: AsyncSession = Depends(get_db)):
    result = await db.execute(select(AppSettings).where(AppSettings.key == KEY_PREFIX + str(comparison_id)))
    row = result.scalar_one_or_none()
    if row is None:
        raise HTTPException(404, "Comparison not found")
    return json.loads(row.value)


@router.put("/saved/{comparison_id}")
async def save(comparison_id: uuid.UUID, inputs: CareerInputs, db: AsyncSession = Depends(get_db)):
    stmt = insert(AppSettings).values(key=KEY_PREFIX + str(comparison_id), value=inputs.model_dump_json())
    await db.execute(stmt.on_conflict_do_update(index_elements=[AppSettings.key],
                     set_={"value": stmt.excluded.value, "updated_at": func.now()}))
    await db.commit()
    return {"id": str(comparison_id), "name": inputs.name}
