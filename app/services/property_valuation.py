import json
import logging
import re
import uuid
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation
from urllib.parse import urljoin, urlsplit

import httpx
from bs4 import BeautifulSoup
from app.timing import timed
from app.timeutils import local_today, utcnow

logger = logging.getLogger(__name__)
from sqlalchemy import select, func, and_
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload
from app.models import Property, PropertyValueHistory, BalanceSnapshot
from app.money import finite_positive

# A scraped home estimate outside this range is a parse error, not a home value
# (e.g. "0" from an empty field, or the wrong number matched on the page).
# Property.current_value and PropertyValueHistory.value are Numeric(14, 2).
MIN_SCRAPED_ESTIMATE = Decimal("1000")
MAX_SCRAPED_ESTIMATE = Decimal("1000000000")


def parse_scraped_estimate(raw) -> Decimal | None:
    """A finite, plausible home value from scraped text, else None.

    Zillow/Redfin text went straight into Decimal(): "NaN" was stored and broke
    every aggregate, and "0" set the home's value (and equity) to $0 (ROADMAP B-16).
    """
    if raw is None:
        return None
    value = finite_positive(str(raw).replace(",", "").replace("$", "").strip())
    if value is None or not (MIN_SCRAPED_ESTIMATE <= value < MAX_SCRAPED_ESTIMATE):
        if raw not in ("", None):
            logger.warning("Ignoring implausible scraped home estimate: %r", str(raw)[:50])
        return None
    return value.quantize(Decimal("0.01"))


# Listing fetches go only to these sites (ROADMAP B-9). Any URL used to be
# fetched, redirects included, so a listing URL could reach internal Docker
# hosts such as http://redis:6379 or the Docker socket proxy.
LISTING_HOSTS = ("zillow.com", "redfin.com")
MAX_LISTING_REDIRECTS = 5
UNSUPPORTED_LISTING_URL = (
    "Only Zillow and Redfin listing URLs (https://www.zillow.com/... or "
    "https://www.redfin.com/...) can be refreshed automatically. The value was not changed."
)


def listing_site(url: str | None) -> str | None:
    """The listing site ("zillow.com" or "redfin.com") an http(s) URL is on,
    a subdomain included, or None. Credentials or a non-default port: None."""
    if not url:
        return None
    try:
        parts = urlsplit(url.strip())
        port = parts.port
    except ValueError:
        return None
    if parts.scheme not in ("http", "https") or parts.username or parts.password:
        return None
    if port not in (None, 80, 443):
        return None
    host = (parts.hostname or "").rstrip(".").lower()
    for allowed in LISTING_HOSTS:
        if host == allowed or host.endswith("." + allowed):
            return allowed
    return None


def is_listing_url(url: str | None) -> bool:
    """True for an http(s) URL on zillow.com or redfin.com (or a subdomain),
    with no credentials and no non-default port."""
    return listing_site(url) is not None


@dataclass
class ValueRefreshResult:
    """Outcome of refreshing a property's value from its listing URL.

    ``updated`` is True only when a new estimate was fetched and saved. When it is
    False, ``error`` says why and the stored value is unchanged.
    """

    property: Property | None
    updated: bool
    error: str | None = None


class PropertyValuationService:
    def __init__(self, db: AsyncSession):
        self.db = db

    async def _fetch_with_headers(self, url: str) -> str | None:
        """Fetch URL with browser-like headers."""
        headers = {
            "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36",
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,image/apng,*/*;q=0.8",
            "Accept-Language": "en-US,en;q=0.9",
            "Accept-Encoding": "gzip, deflate, br",
            "Cache-Control": "no-cache",
            "Pragma": "no-cache",
            "Sec-Ch-Ua": '"Chromium";v="122", "Not(A:Brand";v="24", "Google Chrome";v="122"',
            "Sec-Ch-Ua-Mobile": "?0",
            "Sec-Ch-Ua-Platform": '"macOS"',
            "Sec-Fetch-Dest": "document",
            "Sec-Fetch-Mode": "navigate",
            "Sec-Fetch-Site": "none",
            "Sec-Fetch-User": "?1",
            "Upgrade-Insecure-Requests": "1",
        }

        try:
            # Redirects are followed by hand so every hop is checked (B-9).
            async with httpx.AsyncClient(follow_redirects=False, timeout=30.0, trust_env=False) as client:
                for _ in range(MAX_LISTING_REDIRECTS + 1):
                    if not is_listing_url(url):
                        logger.warning("Refusing to fetch a non-listing URL: %.200s", url)
                        return None
                    with timed("listing.fetch", urlsplit(url).hostname or ""):
                        response = await client.get(url, headers=headers)
                    if response.is_redirect and response.headers.get("location"):
                        url = urljoin(str(response.url), response.headers["location"])
                        continue
                    response.raise_for_status()
                    return response.text
                logger.warning("Too many redirects fetching listing URL")
                return None
        except httpx.HTTPError as e:
            logger.error("Error fetching URL %s: %s", url, e)
            return None

    @staticmethod
    def _ld_offer_prices(soup: BeautifulSoup, product_only: bool):
        """Prices from JSON-LD offers (an offers object or a list of them)."""
        for script in soup.find_all("script", type="application/ld+json"):
            try:
                data = json.loads(script.string)
            except (json.JSONDecodeError, TypeError):
                continue
            if not isinstance(data, dict):
                continue
            if product_only and data.get("@type") != "Product":
                continue
            offers = data.get("offers")
            for offer in offers if isinstance(offers, list) else [offers]:
                if isinstance(offer, dict) and "price" in offer:
                    yield str(offer["price"])

    @staticmethod
    def _meta_price(soup: BeautifulSoup):
        og_price = soup.find("meta", property="product:price:amount")
        if og_price and og_price.get("content"):
            yield og_price["content"]

    def _redfin_candidates(self, soup: BeautifulSoup):
        """Raw estimate strings from a Redfin page, most reliable method first."""
        price_elem = soup.find("div", {"class": "statsValue"})
        if price_elem:
            price_match = re.search(r"\$([0-9,]+)", price_elem.get_text(strip=True))
            if price_match:
                yield price_match.group(1)
        yield from self._ld_offer_prices(soup, product_only=True)
        yield from self._meta_price(soup)

    def _zillow_candidates(self, soup: BeautifulSoup):
        """Raw Zestimate strings from a Zillow page, most reliable method first."""
        # Method 1: preloaded Apollo state (most reliable). Every "zestimate" in
        # it, in page order, so a 0 or null for one entry doesn't end the search.
        for script in soup.find_all("script"):
            if script.string and "gdpClientCache" in script.string:
                # The cache is usually a JSON string inside the page's JSON, so
                # its quotes may arrive backslash-escaped (\"zestimate\":123).
                for match in re.finditer(r'\\?"zestimate\\?"\s*:\s*(\d+)', script.string):
                    yield match.group(1)

        # Method 2: __NEXT_DATA__ (Next.js data)
        next_data = soup.find("script", id="__NEXT_DATA__")
        if next_data and next_data.string:
            try:
                data = json.loads(next_data.string)
                init_data = data.get("props", {}).get("pageProps", {}).get("initialData")
                if isinstance(init_data, dict) and init_data.get("zestimate"):
                    yield str(init_data["zestimate"])
            except (json.JSONDecodeError, AttributeError, TypeError):
                pass

        # Method 3: JSON-LD structured data
        yield from self._ld_offer_prices(soup, product_only=False)
        # Method 4: meta tags
        yield from self._meta_price(soup)
        # Method 5: regex on page text (last resort)
        match = re.search(r"Zestimate[®:\s]*\$([0-9,]+)", soup.get_text(), re.IGNORECASE)
        if match:
            yield match.group(1)

    @staticmethod
    def _first_valid_estimate(candidates) -> Decimal | None:
        """The first candidate that is a plausible home value.

        Each method used to stop the search as soon as it found any non-empty
        string, so a bad first value (e.g. a "0" Zestimate) meant no estimate at
        all even when a later method had a good one.
        """
        for raw in candidates:
            value = parse_scraped_estimate(raw)
            if value is not None:
                return value
        return None

    async def fetch_redfin_estimate(self, redfin_url: str) -> dict | None:
        """Fetch estimate from Redfin URL."""
        try:
            html = await self._fetch_with_headers(redfin_url)
            if not html:
                return None
            soup = BeautifulSoup(html, "lxml")
            estimate = self._first_valid_estimate(self._redfin_candidates(soup))
            if estimate is None:
                return None
            return {"estimate": estimate, "source": "redfin"}
        except (ValueError, InvalidOperation, AttributeError) as e:
            logger.error("Error parsing Redfin estimate: %s", e)
            return None

    async def fetch_zillow_estimate(self, zillow_url: str) -> dict | None:
        """Fetch Zestimate from Zillow URL."""
        try:
            html = await self._fetch_with_headers(zillow_url)
            if not html:
                return None
            zpid_match = re.search(r"/(\d+)_zpid", zillow_url)
            soup = BeautifulSoup(html, "lxml")
            estimate = self._first_valid_estimate(self._zillow_candidates(soup))
            if estimate is None:
                return None
            return {
                "estimate": estimate,
                "zpid": zpid_match.group(1) if zpid_match else None,
                "source": "zillow",
            }
        except (ValueError, InvalidOperation, AttributeError) as e:
            logger.error("Error parsing Zillow estimate: %s", e)
            return None

    async def fetch_estimate(self, url: str) -> dict | None:
        """Fetch property estimate from URL (picks the parser by the URL's host)."""
        site = listing_site(url)
        # By host, not substring: https://zillow.com/?r=redfin.com is Zillow.
        if site == "redfin.com":
            return await self.fetch_redfin_estimate(url)
        elif site == "zillow.com":
            return await self.fetch_zillow_estimate(url)
        else:
            # Try both
            result = await self.fetch_zillow_estimate(url)
            if not result:
                result = await self.fetch_redfin_estimate(url)
            return result

    async def _load_property(self, property_id: str) -> Property | None:
        result = await self.db.execute(
            select(Property)
            .options(selectinload(Property.loan_account))
            .where(Property.id == uuid.UUID(property_id))
        )
        return result.scalar_one_or_none()

    async def _apply_value(self, prop: Property, value: Decimal, source: str) -> None:
        prop.current_value = value
        prop.value_last_updated = utcnow()
        # One history point per day (UI-30): a second update today replaces
        # today's point instead of adding a duplicate. Older duplicates stay
        # stored (never rewritten) and the page shows the day's last one.
        today = local_today()
        todays = (await self.db.execute(
            select(PropertyValueHistory)
            .where(PropertyValueHistory.property_id == prop.id, PropertyValueHistory.date == today)
            .order_by(PropertyValueHistory.created_at.desc())
            .limit(1)
        )).scalar_one_or_none()
        if todays is not None:
            todays.value = value
            todays.source = source
            todays.created_at = utcnow()
        else:
            self.db.add(PropertyValueHistory(
                property_id=prop.id,
                date=today,
                value=value,
                source=source,
            ))
        await self.db.commit()

    async def refresh_value_from_url(self, property_id: str) -> ValueRefreshResult:
        """Fetch a new estimate from the property's listing URL and save it.

        Unlike checking ``current_value`` afterwards, this tells the caller whether
        anything was actually fetched: a blocked or rejected fetch leaves the old
        value in place, which used to be reported as a successful update (B-7).
        """
        prop = await self._load_property(property_id)
        if prop is None:
            return ValueRefreshResult(None, False, "Property not found.")
        if not prop.zillow_url:
            return ValueRefreshResult(prop, False, "Add a Zillow or Redfin listing URL first.")
        if not is_listing_url(prop.zillow_url):
            return ValueRefreshResult(prop, False, UNSUPPORTED_LISTING_URL)

        estimate_data = await self.fetch_estimate(prop.zillow_url)
        if not estimate_data:
            return ValueRefreshResult(
                prop,
                False,
                "Couldn't get an estimate from the listing. The site may have blocked the "
                "request, or the page didn't show a usable value. The value was not changed.",
            )

        if estimate_data.get("zpid"):
            prop.zillow_zpid = estimate_data["zpid"]
        await self._apply_value(prop, estimate_data["estimate"], estimate_data.get("source", "auto"))
        return ValueRefreshResult(prop, True)

    async def update_property_value(
        self,
        property_id: str,
        value: Decimal | None = None,
        source: str = "manual",
    ) -> Property | None:
        """Set a property's value; with no value, try its listing URL.

        Returns the property (or None if it doesn't exist) whether or not a value
        was saved. Use refresh_value_from_url when the caller needs to know.
        """
        if value is None:
            result = await self.refresh_value_from_url(property_id)
            return result.property

        prop = await self._load_property(property_id)
        if prop is None:
            return None
        await self._apply_value(prop, value, source)
        return prop

    async def get_property_with_equity(self, property_id: str) -> dict | None:
        """Get property details including calculated equity."""
        result = await self.db.execute(
            select(Property)
            .options(selectinload(Property.loan_account))
            .where(Property.id == uuid.UUID(property_id))
        )
        prop = result.scalar_one_or_none()

        if not prop:
            return None

        loan_balance = Decimal("0")
        loan_balance_known = not prop.loan_account_id
        if prop.loan_account_id:
            # Get latest balance for linked loan
            subq = (
                select(func.max(BalanceSnapshot.date))
                .where(BalanceSnapshot.account_id == prop.loan_account_id)
                .scalar_subquery()
            )
            balance_result = await self.db.execute(
                select(BalanceSnapshot.balance)
                .where(
                    and_(
                        BalanceSnapshot.account_id == prop.loan_account_id,
                        BalanceSnapshot.date == subq,
                    )
                )
            )
            balance = balance_result.scalar_one_or_none()
            loan_balance_known = balance is not None
            if balance:
                # Loan balances are typically stored as negative
                loan_balance = abs(balance)

        # Apply ownership percentage
        ownership_pct = prop.ownership_percent / Decimal("100")
        adjusted_value = (prop.current_value or Decimal("0")) * ownership_pct
        adjusted_loan = loan_balance * ownership_pct

        equity = None
        if prop.current_value is not None:
            equity = adjusted_value - adjusted_loan

        return {
            "loan_balance_known": loan_balance_known,
            "property": prop,
            "loan_balance": adjusted_loan,
            "equity": equity,
            "full_value": prop.current_value,
            "full_loan": loan_balance,
            "adjusted_value": adjusted_value,
        }

    async def get_all_properties_with_equity(self) -> list[dict]:
        """Get all properties with equity calculations."""
        result = await self.db.execute(
            select(Property)
            .options(selectinload(Property.loan_account))
            .where(Property.is_active == True)
            .order_by(Property.name)
        )
        properties = result.scalars().all()

        results = []
        for prop in properties:
            data = await self.get_property_with_equity(str(prop.id))
            if data:
                results.append(data)

        return results
