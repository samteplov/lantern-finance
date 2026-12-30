import html
from decimal import Decimal
from fastapi import APIRouter, Depends, Request, Form
from fastapi.responses import HTMLResponse
from app.ids import parse_uuid
from app.money import parse_decimal
from app.template_utils import Jinja2Templates
from sqlalchemy import select, func
from sqlalchemy.ext.asyncio import AsyncSession
from app.database import get_db
from app.models import Holding, Account, AccountType
from app.services.stock_prices import StockPriceService
from app.services.holdings_value import holding_value
from app.timeutils import utcnow

router = APIRouter(prefix="/holdings")
templates = Jinja2Templates(directory="app/templates")

HOLDING_CLASS_OPTIONS = [
    (Holding.HOLDING_CLASS_UNCATEGORIZED, "Uncategorized"),
    (Holding.HOLDING_CLASS_LARGE_CAP, "Large Cap"),
    (Holding.HOLDING_CLASS_MID_CAP, "Mid Cap"),
    (Holding.HOLDING_CLASS_SMALL_CAP, "Small Cap"),
    (Holding.HOLDING_CLASS_INTERNATIONAL, "International"),
    (Holding.HOLDING_CLASS_BOND, "Bond"),
    (Holding.HOLDING_CLASS_CASH, "Cash"),
    (Holding.HOLDING_CLASS_REIT, "REIT"),
    (Holding.HOLDING_CLASS_CRYPTO, "Crypto"),
    (Holding.HOLDING_CLASS_OTHER, "Other"),
]


def normalize_holding_class(value: str | None) -> str:
    allowed = {item[0] for item in HOLDING_CLASS_OPTIONS}
    normalized = (value or Holding.HOLDING_CLASS_UNCATEGORIZED).strip().lower()
    if normalized not in allowed:
        return Holding.HOLDING_CLASS_UNCATEGORIZED
    return normalized


@router.get("/account/{account_id}", response_class=HTMLResponse)
async def holdings_list(
    request: Request,
    account_id: str,
    db: AsyncSession = Depends(get_db),
):
    # Get account
    account_result = await db.execute(
        select(Account).where(Account.id == parse_uuid(account_id))
    )
    account = account_result.scalar_one_or_none()

    if not account:
        return HTMLResponse("Account not found", status_code=404)
    if account.account_type != AccountType.INVESTMENT:
        return HTMLResponse("Holdings are only supported for investment accounts", status_code=400)

    # Get holdings
    result = await db.execute(
        select(Holding)
        .where(Holding.account_id == parse_uuid(account_id))
        .order_by(Holding.ticker)
    )
    holdings = result.scalars().all()

    # Calculate totals
    # C-8: unpriced holdings count at cost basis; ones with neither are listed.
    total_value = sum((holding_value(h) or Decimal("0") for h in holdings), Decimal("0"))
    unpriced = [h for h in holdings if h.last_price is None]
    unvalued = [h for h in unpriced if holding_value(h) is None]
    # Gain is only meaningful where both value and basis are known; otherwise
    # a holding with no basis would count its full value as gain.
    comparable = [h for h in holdings if h.market_value is not None and h.cost_basis is not None]
    total_cost = sum((h.cost_basis for h in comparable), Decimal("0"))
    total_gain = (
        sum((h.market_value for h in comparable), Decimal("0")) - total_cost
        if total_cost > 0
        else Decimal("0")
    )

    return templates.TemplateResponse(
        "holdings/index.html",
        {
            "request": request,
            "account": account,
            "holdings": holdings,
            "total_value": total_value,
            "total_cost": total_cost,
            "total_gain": total_gain,
            "unpriced_count": len(unpriced),
            "unvalued_count": len(unvalued),
        },
    )


@router.get("/account/{account_id}/new", response_class=HTMLResponse)
async def new_holding_form(
    request: Request,
    account_id: str,
    db: AsyncSession = Depends(get_db),
):
    account_result = await db.execute(
        select(Account).where(Account.id == parse_uuid(account_id))
    )
    account = account_result.scalar_one_or_none()
    if not account:
        return HTMLResponse("Account not found", status_code=404)
    if account.account_type != AccountType.INVESTMENT:
        return HTMLResponse("Holdings are only supported for investment accounts", status_code=400)

    return templates.TemplateResponse(
        "holdings/form.html",
        {
            "request": request,
            "account": account,
            "holding": None,
            "holding_class_options": HOLDING_CLASS_OPTIONS,
        },
    )


PRICE_SOURCES = {"yfinance", "tsp"}
# Column limits on holdings (B-19): crafted or extreme input used to overflow
# them on Postgres and return a 500.
MAX_TICKER_LENGTH = 20  # String(20)
MAX_COST_BASIS_PER_SHARE = Decimal("10000000000")  # Numeric(14, 4) holds < 10^10


def _cost_basis_per_share(cost_basis: Decimal | None, shares: Decimal) -> Decimal | None:
    """Cost basis per share, or ValueError when it won't fit its column."""
    if not cost_basis or not shares:
        return None
    per_share = cost_basis / shares
    if per_share >= MAX_COST_BASIS_PER_SHARE:
        raise ValueError(
            "Cost basis per share is too large. Check the share count and cost basis."
        )
    return per_share


def _validate_source_and_ticker(ticker: str, price_source: str | None) -> tuple[str, str]:
    """Return (normalized ticker, source), or ValueError with a user-facing message."""
    source = (price_source or "yfinance").strip().lower()
    if source not in PRICE_SOURCES:
        raise ValueError("Unknown price source.")
    normalized_ticker = (ticker or "").strip().upper()
    if source == "tsp":
        normalized_ticker = StockPriceService.normalize_tsp_symbol(normalized_ticker)
    if not normalized_ticker:
        raise ValueError("Ticker is required.")
    if len(normalized_ticker) > MAX_TICKER_LENGTH:
        raise ValueError(f"Ticker must be {MAX_TICKER_LENGTH} characters or fewer.")
    return normalized_ticker, source


@router.post("/account/{account_id}", response_class=HTMLResponse)
async def create_holding(
    request: Request,
    account_id: str,
    db: AsyncSession = Depends(get_db),
    ticker: str = Form(...),
    price_source: str = Form("yfinance"),
    holding_class: str = Form(Holding.HOLDING_CLASS_UNCATEGORIZED),
    shares: str = Form(...),
    cost_basis: str = Form(None),
):
    account_result = await db.execute(
        select(Account).where(Account.id == parse_uuid(account_id))
    )
    account = account_result.scalar_one_or_none()
    if not account:
        return HTMLResponse("Account not found", status_code=404)
    if account.account_type != AccountType.INVESTMENT:
        return HTMLResponse("Holdings are only supported for investment accounts", status_code=400)

    try:
        parsed_shares = parse_decimal(shares, "Shares")
        parsed_cost_basis = parse_decimal(cost_basis, "Cost basis") if cost_basis and cost_basis.strip() else None
        cost_basis_per_share = _cost_basis_per_share(parsed_cost_basis, parsed_shares)
        normalized_ticker, source = _validate_source_and_ticker(ticker, price_source)
    except ValueError as exc:
        return HTMLResponse(str(exc), status_code=400)

    service = StockPriceService(db)

    # Validate ticker and get current price from selected source
    price_data = await service.validate_ticker(normalized_ticker, source)
    if source == "tsp" and not service.is_valid_tsp_symbol(normalized_ticker):
        return HTMLResponse(
            "Invalid TSP fund code. Use G, F, C, S, I, or L fund year codes (e.g., L2050).",
            status_code=400,
        )

    holding = Holding(
        account_id=parse_uuid(account_id),
        ticker=normalized_ticker,
        price_source=source,
        holding_class=normalize_holding_class(holding_class),
        name=price_data.get("name") if price_data else service.TSP_CODE_TO_NAME.get(normalized_ticker),
        shares=parsed_shares,
        cost_basis=parsed_cost_basis,
        last_price=Decimal(str(price_data["price"])) if price_data and price_data.get("price") else None,
    )

    holding.cost_basis_per_share = cost_basis_per_share

    if price_data and price_data.get("price"):
        holding.last_price_updated = utcnow()

    db.add(holding)
    await db.commit()

    return HTMLResponse(
        headers={"HX-Redirect": f"/holdings/account/{account_id}"},
        content="",
    )


@router.get("/{holding_id}/edit", response_class=HTMLResponse)
async def edit_holding_form(
    request: Request,
    holding_id: str,
    db: AsyncSession = Depends(get_db),
):
    result = await db.execute(
        select(Holding).where(Holding.id == parse_uuid(holding_id))
    )
    holding = result.scalar_one_or_none()

    if not holding:
        return HTMLResponse("Holding not found", status_code=404)

    account_result = await db.execute(
        select(Account).where(Account.id == holding.account_id)
    )
    account = account_result.scalar_one_or_none()

    return templates.TemplateResponse(
        "holdings/form.html",
        {
            "request": request,
            "account": account,
            "holding": holding,
            "holding_class_options": HOLDING_CLASS_OPTIONS,
        },
    )


@router.put("/{holding_id}", response_class=HTMLResponse)
async def update_holding(
    request: Request,
    holding_id: str,
    db: AsyncSession = Depends(get_db),
    ticker: str = Form(...),
    price_source: str = Form("yfinance"),
    holding_class: str = Form(Holding.HOLDING_CLASS_UNCATEGORIZED),
    shares: str = Form(...),
    cost_basis: str = Form(None),
):
    result = await db.execute(
        select(Holding).where(Holding.id == parse_uuid(holding_id))
    )
    holding = result.scalar_one_or_none()

    if not holding:
        return HTMLResponse("Holding not found", status_code=404)

    try:
        parsed_shares = parse_decimal(shares, "Shares")
        parsed_cost_basis = parse_decimal(cost_basis, "Cost basis") if cost_basis and cost_basis.strip() else None
        cost_basis_per_share = _cost_basis_per_share(parsed_cost_basis, parsed_shares)
        normalized_ticker, source = _validate_source_and_ticker(ticker, price_source)
    except ValueError as exc:
        return HTMLResponse(str(exc), status_code=400)

    # A different instrument must not keep the old one's price/name if the new
    # price can't be fetched; that would silently misvalue the holding.
    if normalized_ticker != holding.ticker or source != (holding.price_source or "yfinance").lower():
        holding.last_price = None
        holding.last_price_updated = None
        holding.name = None

    holding.ticker = normalized_ticker
    holding.price_source = source
    holding.holding_class = normalize_holding_class(holding_class)
    holding.shares = parsed_shares
    holding.cost_basis = parsed_cost_basis

    holding.cost_basis_per_share = cost_basis_per_share

    # Refresh cached price using the selected provider.
    service = StockPriceService(db)
    price_data = await service.validate_ticker(holding.ticker, source)
    if source == "tsp" and not service.is_valid_tsp_symbol(holding.ticker):
        return HTMLResponse(
            "Invalid TSP fund code. Use G, F, C, S, I, or L fund year codes (e.g., L2050).",
            status_code=400,
        )
    if price_data and price_data.get("price"):
        holding.last_price = Decimal(str(price_data["price"]))
        if price_data.get("name"):
            holding.name = price_data["name"]
        holding.last_price_updated = utcnow()

    await db.commit()

    return HTMLResponse(
        headers={"HX-Redirect": f"/holdings/account/{holding.account_id}"},
        content="",
    )


@router.delete("/{holding_id}", response_class=HTMLResponse)
async def delete_holding(
    request: Request,
    holding_id: str,
    db: AsyncSession = Depends(get_db),
):
    result = await db.execute(
        select(Holding).where(Holding.id == parse_uuid(holding_id))
    )
    holding = result.scalar_one_or_none()

    if holding:
        account_id = holding.account_id
        await db.delete(holding)
        await db.commit()

        return HTMLResponse(
            headers={"HX-Redirect": f"/holdings/account/{account_id}"},
            content="",
        )

    return HTMLResponse("Holding not found", status_code=404)


@router.post("/{holding_id}/refresh-price", response_class=HTMLResponse)
async def refresh_holding_price(
    request: Request,
    holding_id: str,
    db: AsyncSession = Depends(get_db),
):
    # The button uses hx-swap="none", so the old <script> partials never ran:
    # the page didn't update and failures were invisible (UI-19). Success now
    # reloads the page via HX-Refresh; failure is a 4xx/5xx with a message,
    # which base.html shows in the error toast.
    holding_uuid = parse_uuid(holding_id)
    holding = await db.get(Holding, holding_uuid)
    if holding is None:
        return HTMLResponse("Holding not found", status_code=404)
    ticker = html.escape(holding.ticker)  # the error toast parses the body as HTML
    previous_update = holding.last_price_updated

    service = StockPriceService(db)
    holding = await service.update_holding_price(str(holding_uuid))

    # The service returns the holding even when the fetch failed, so compare
    # timestamps rather than trusting a (possibly old) last_price.
    if holding and holding.last_price and holding.last_price_updated != previous_update:
        return HTMLResponse(f"Updated {ticker}", headers={"HX-Refresh": "true"})
    return HTMLResponse(
        f"Could not fetch a price for {ticker}. The previous price was kept.",
        status_code=502,
    )


@router.post("/account/{account_id}/refresh-all", response_class=HTMLResponse)
async def refresh_all_prices(
    request: Request,
    account_id: str,
    db: AsyncSession = Depends(get_db),
):
    account_result = await db.execute(
        select(Account).where(Account.id == parse_uuid(account_id))
    )
    account = account_result.scalar_one_or_none()
    if not account:
        return HTMLResponse("Account not found", status_code=404)
    if account.account_type != AccountType.INVESTMENT:
        return HTMLResponse("Holdings are only supported for investment accounts", status_code=400)

    service = StockPriceService(db)
    updated = await service.update_all_holdings(account_id, force_tsp_refresh=True)

    return HTMLResponse(
        headers={"HX-Refresh": "true"},
        content=f"Updated {updated} holdings",
    )


@router.post("/validate-ticker", response_class=HTMLResponse)
async def validate_ticker(
    request: Request,
    db: AsyncSession = Depends(get_db),
    ticker: str = Form(""),
    price_source: str = Form("yfinance"),
):
    if not ticker.strip():
        return templates.TemplateResponse(
            "holdings/partials/ticker_invalid.html",
            {"request": request, "ticker": ""},
        )

    service = StockPriceService(db)
    source = (price_source or "yfinance").lower()
    normalized_ticker = ticker
    if source == "tsp":
        normalized_ticker = service.normalize_tsp_symbol(ticker)
    data = await service.validate_ticker(normalized_ticker, source)

    if source == "tsp" and not data and service.is_valid_tsp_symbol(normalized_ticker):
        data = {
            "ticker": normalized_ticker,
            "name": service.TSP_CODE_TO_NAME.get(normalized_ticker, f"TSP {normalized_ticker}"),
            "price": None,
            "currency": "USD",
        }

    if data:
        return templates.TemplateResponse(
            "holdings/partials/ticker_valid.html",
            {"request": request, "ticker_data": data},
        )
    else:
        return templates.TemplateResponse(
            "holdings/partials/ticker_invalid.html",
            {"request": request, "ticker": normalized_ticker},
        )


@router.post("/refresh-all", response_class=HTMLResponse)
async def refresh_all_prices_global(
    request: Request,
    db: AsyncSession = Depends(get_db),
):
    service = StockPriceService(db)
    updated = await service.update_all_holdings(force_tsp_refresh=True)

    return HTMLResponse(
        headers={"HX-Refresh": "true"},
        content=f"Updated {updated} holdings",
    )
