from datetime import date
from decimal import Decimal

from dateutil.relativedelta import relativedelta
from sqlalchemy import and_, func, select, extract
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import (
    Account,
    AccountType,
    BalanceSnapshot,
    Category,
    Holding,
    PlanSettings,
    Property,
    Transaction,
)
from app.money import parse_decimal, parse_money
from app.services.calculations import floor0, flow_amount_expr, owed_and_credit
from app.services.holdings_value import manual_holdings_values
from app.timeutils import local_today

# Matches the form's min/max (plan/index.html).
MIN_PROJECTION_YEARS = 1
MAX_PROJECTION_YEARS = 50
RATE_FIELDS = (
    "cash_return_rate",
    "taxable_return_rate",
    "retirement_return_rate",
    "real_estate_return_rate",
    "liability_interest_rate",
    "mortgage_interest_rate",
)
AMOUNT_FIELDS = (
    "monthly_cash_contribution",
    "monthly_taxable_contribution",
    "monthly_retirement_contribution",
    "monthly_employer_match",
    "monthly_real_estate_contribution",
    "monthly_liability_payment",
    "monthly_mortgage_payment",
)
# Added later (C-7): a form posted without them keeps the saved value.
OPTIONAL_FIELDS = {"mortgage_interest_rate", "monthly_mortgage_payment"}
# The Plan form's labels, so an error names the field ("Rates is too large." didn't).
FIELD_LABELS = {
    "cash_return_rate": "Cash / HYSA %",
    "taxable_return_rate": "Taxable Investments %",
    "retirement_return_rate": "Retirement %",
    "real_estate_return_rate": "Property Value Growth %",
    "mortgage_interest_rate": "Mortgage Interest %",
    "liability_interest_rate": "Other Debt Interest %",
    "monthly_cash_contribution": "Monthly Cash / HYSA contribution",
    "monthly_taxable_contribution": "Monthly taxable investment contribution",
    "monthly_retirement_contribution": "Monthly retirement contribution",
    "monthly_employer_match": "Employer Match",
    "monthly_real_estate_contribution": "Extra Mortgage Principal",
    "monthly_mortgage_payment": "Mortgage Payment",
    "monthly_liability_payment": "Other Debt Payment",
}


def monthly_growth_rate(percent) -> Decimal:
    """Monthly rate that compounds to `percent` a year (C-17): 7% means 7%/yr,
    as in the military calculator, not 7.23% from 7%/12 compounded monthly."""
    rate = _to_decimal(percent)
    if not rate.is_finite():  # a row saved before validation existed
        return Decimal(0)
    annual = Decimal(1) + rate / Decimal(100)
    if annual <= 0:
        return Decimal(-1)
    return annual ** (Decimal(1) / Decimal(12)) - Decimal(1)


def monthly_interest_rate(percent) -> Decimal:
    """Loan APRs are nominal and compound monthly: APR / 12."""
    rate = _to_decimal(percent)
    return rate / Decimal(100) / Decimal(12) if rate.is_finite() else Decimal(0)


def _to_decimal(value, default: str = "0.00") -> Decimal:
    if value is None:
        return Decimal(default)
    if isinstance(value, Decimal):
        return value
    return Decimal(str(value))


class PlanningService:
    def __init__(self, db: AsyncSession):
        self.db = db

    async def get_or_create_plan_settings(self) -> PlanSettings:
        result = await self.db.execute(
            select(PlanSettings).order_by(PlanSettings.updated_at.desc()).limit(1)
        )
        settings = result.scalar_one_or_none()
        if settings:
            return settings

        defaults = await self._build_default_plan_settings()
        settings = PlanSettings(**defaults)
        self.db.add(settings)
        await self.db.commit()
        await self.db.refresh(settings)
        return settings

    async def update_plan_settings(self, settings: PlanSettings, form_data: dict) -> PlanSettings:
        # Parse and validate every field before assigning any, so a bad value
        # never leaves a half-updated settings object (which the error page would
        # then project with, e.g. thousands of years).
        values = {
            "name": form_data["name"].strip()[:100] or "Default Plan",
            "projection_years": self._parse_years(form_data["projection_years"]),
        }
        for field in RATE_FIELDS:
            if form_data.get(field) is None and field in OPTIONAL_FIELDS:
                continue
            values[field] = self._parse_percent(form_data[field], FIELD_LABELS.get(field, "Rates"))
        for field in AMOUNT_FIELDS:
            if form_data.get(field) is None and field in OPTIONAL_FIELDS:
                continue
            values[field] = self._parse_amount(form_data[field], FIELD_LABELS.get(field, "Amounts"))
        for field, value in values.items():
            setattr(settings, field, value)
        await self.db.commit()
        await self.db.refresh(settings)
        return settings

    @staticmethod
    def _parse_years(raw: str) -> int:
        try:
            years = int(str(raw).strip())
        except ValueError:
            raise ValueError("Projection years must be a whole number.") from None
        if not MIN_PROJECTION_YEARS <= years <= MAX_PROJECTION_YEARS:
            raise ValueError(
                f"Projection years must be between {MIN_PROJECTION_YEARS} and {MAX_PROJECTION_YEARS}."
            )
        return years

    @staticmethod
    def _parse_amount(raw: str, label: str = "Amounts") -> Decimal:
        # parse_money rejects NaN/Infinity and values too large for Numeric(12, 2).
        value = parse_money(raw or "0", label)
        if value < 0:
            raise ValueError(f"{label} cannot be negative.")
        return value

    @staticmethod
    def _parse_percent(raw: str, label: str = "Rates") -> Decimal:
        # Numeric(5, 2) holds up to 999.99; Infinity used to be stored and then
        # broke every projection.
        value = parse_decimal(raw or "0", label, max_abs=Decimal(1000), allow_negative=True)
        if value < Decimal(-100):
            raise ValueError(f"{label} cannot be less than -100%.")
        return value.quantize(Decimal("0.01"))

    async def _build_default_plan_settings(self) -> dict:
        contribution_defaults = await self.get_default_monthly_contributions()
        liability_payment_default = await self.get_default_monthly_liability_payment()
        mortgage_payment_default = await self.get_default_monthly_liability_payment(mortgages=True)
        return {
            "name": "Default Plan",
            "projection_years": 10,
            "cash_return_rate": Decimal("4.00"),
            "taxable_return_rate": Decimal("7.00"),
            "retirement_return_rate": Decimal("7.00"),
            "real_estate_return_rate": Decimal("3.00"),
            "liability_interest_rate": Decimal("5.00"),
            "mortgage_interest_rate": Decimal("6.00"),
            "monthly_cash_contribution": contribution_defaults["cash"],
            "monthly_taxable_contribution": contribution_defaults["taxable"],
            "monthly_retirement_contribution": contribution_defaults["retirement"],
            "monthly_employer_match": contribution_defaults["employer_match"],
            "monthly_real_estate_contribution": Decimal("0.00"),
            "monthly_liability_payment": liability_payment_default,
            "monthly_mortgage_payment": mortgage_payment_default,
        }

    async def get_default_monthly_liability_payment(self, mortgages: bool = False) -> Decimal:
        """Sum of fixed payments on loans: those linked to a property (mortgages)
        or the rest. The projection pays each group down separately (C-7)."""
        linked = select(Property.loan_account_id).where(
            Property.is_active == True, Property.loan_account_id.isnot(None)
        )
        result = await self.db.execute(
            select(func.sum(Account.fixed_monthly_payment))
            .where(
                and_(
                    Account.is_active == True,
                    Account.fixed_monthly_payment.isnot(None),
                    Account.account_type.in_([AccountType.LOAN, AccountType.REAL_ESTATE]),
                    Account.id.in_(linked) if mortgages else Account.id.notin_(linked),
                )
            )
        )
        return _to_decimal(result.scalar_one_or_none())

    async def get_default_monthly_contributions(self, months: int = 6) -> dict:
        today = local_today()
        month_floor = (today.year * 12 + today.month - 1) - (months - 1)
        start_year = month_floor // 12
        start_month = month_floor % 12 + 1
        start_date = date(start_year, start_month, 1)

        result = await self.db.execute(
            select(
                Category.investment_flow_type,
                Account.is_retirement,
                Account.account_type,
                func.sum(flow_amount_expr()).label("total"),
            )
            .join(Account, Transaction.account_id == Account.id)
            .join(Category, Transaction.category_id == Category.id)
            .where(
                and_(
                    Transaction.date >= start_date,
                    Transaction.is_hidden == False,
                    Transaction.is_transfer == False,
                    Account.is_active == True,
                    Category.investment_flow_type.in_(
                        [
                            Category.INVESTMENT_FLOW_CONTRIBUTION,
                            Category.INVESTMENT_FLOW_EMPLOYER_MATCH,
                        ]
                    ),
                )
            )
            .group_by(
                Category.investment_flow_type,
                Account.is_retirement,
                Account.account_type,
                # One row per account and month, floored below (C-4).
                Account.id,
                extract("year", Transaction.date),
                extract("month", Transaction.date),
            )
        )
        totals = {
            "cash": Decimal("0.00"),
            "taxable": Decimal("0.00"),
            "retirement": Decimal("0.00"),
            "employer_match": Decimal("0.00"),
        }
        for flow_type, is_retirement, account_type, total in result.all():
            amount = floor0(_to_decimal(total))
            if flow_type == Category.INVESTMENT_FLOW_EMPLOYER_MATCH:
                totals["employer_match"] += amount
            elif is_retirement:
                # Retirement wins over savings everywhere (docs/metrics.md).
                totals["retirement"] += amount
            elif account_type in {AccountType.SAVINGS, AccountType.SAVINGS.value}:
                totals["cash"] += amount
            else:
                totals["taxable"] += amount

        month_count = Decimal(str(max(months, 1)))
        return {
            key: (value / month_count).quantize(Decimal("0.01"))
            for key, value in totals.items()
        }

    async def get_starting_snapshot(self) -> dict:
        property_loans_result = await self.db.execute(
            select(Property.loan_account_id)
            .where(Property.is_active == True)
            .where(Property.loan_account_id.isnot(None))
        )
        property_linked_loan_ids = {row[0] for row in property_loans_result}

        subq = (
            select(
                BalanceSnapshot.account_id,
                func.max(BalanceSnapshot.date).label("max_date"),
            )
            .group_by(BalanceSnapshot.account_id)
            .subquery()
        )

        result = await self.db.execute(
            select(Account, BalanceSnapshot.balance)
            .outerjoin(subq, Account.id == subq.c.account_id)
            .outerjoin(
                BalanceSnapshot,
                and_(
                    BalanceSnapshot.account_id == subq.c.account_id,
                    BalanceSnapshot.date == subq.c.max_date,
                ),
            )
            .where(Account.is_active == True)
        )

        cash_total = Decimal("0.00")
        taxable_total = Decimal("0.00")
        retirement_total = Decimal("0.00")
        liabilities_total = Decimal("0.00")

        rows = result.all()
        holdings_values = await manual_holdings_values(self.db, [account for account, _ in rows])
        for account, balance in rows:
            # Manual investment accounts are worth their holdings (C-8).
            amount = _to_decimal(holdings_values.get(account.id, balance))

            if account.is_asset:
                # Retirement wins, as for contributions above and the Annual
                # Report's asset groups, so a pot's balance and deposits match.
                if account.is_retirement:
                    retirement_total += amount
                elif account.account_type in {AccountType.CHECKING, AccountType.SAVINGS}:
                    cash_total += amount
                else:
                    taxable_total += amount
            elif account.id not in property_linked_loan_ids:
                owed, credit = owed_and_credit(account, amount)  # C-11
                liabilities_total += owed
                cash_total += credit

        property_result = await self.db.execute(
            select(
                func.coalesce(func.sum(Property.current_value * (Property.ownership_percent / Decimal("100.00"))), 0)
            ).where(Property.is_active == True)
        )
        property_value_total = _to_decimal(property_result.scalar_one_or_none())

        from app.services.property_valuation import PropertyValuationService

        property_service = PropertyValuationService(self.db)
        property_data = await property_service.get_all_properties_with_equity()
        # C-11: one equity rule on every page. A property with no value still
        # owes its loan (equity = -loan), as on the dashboard; dropping it made
        # the loan vanish from /plan and the military calculator.
        real_estate_equity = sum(
            (_to_decimal(p["adjusted_value"]) - _to_decimal(p["loan_balance"]) for p in property_data),
            Decimal("0.00"),
        )
        # Property-linked loans (C-7): the full balances, which the full
        # mortgage payment amortizes, and the owned share, which is what equity
        # subtracts. Every property counts (C-11: equity is value - loan even
        # with no value entered), so the two full totals are now equal.
        mortgage_balance = sum((_to_decimal(p["loan_balance"]) for p in property_data), Decimal("0.00"))
        mortgage_full_balance = sum((_to_decimal(p["full_loan"]) for p in property_data), Decimal("0.00"))
        all_mortgages_full_balance = sum((_to_decimal(p["full_loan"]) for p in property_data), Decimal("0.00"))

        return {
            "cash": cash_total,
            "taxable": taxable_total,
            "retirement": retirement_total,
            "real_estate_equity": real_estate_equity,
            "real_estate_value": property_value_total,
            "mortgage_balance": mortgage_balance,
            "mortgage_full_balance": mortgage_full_balance,
            "all_mortgages_full_balance": all_mortgages_full_balance,
            "liabilities": liabilities_total,
            "net_worth": cash_total + taxable_total + retirement_total + real_estate_equity - liabilities_total,
        }

    async def build_projection(self, settings: PlanSettings) -> dict:
        start = await self.get_starting_snapshot()
        # Clamp too: a row saved before validation existed may hold any value.
        years = min(max(MIN_PROJECTION_YEARS, int(settings.projection_years)), MAX_PROJECTION_YEARS)
        months = years * 12

        cash = _to_decimal(settings.monthly_cash_contribution)
        taxable = _to_decimal(settings.monthly_taxable_contribution)
        retirement = _to_decimal(settings.monthly_retirement_contribution)
        employer_match = _to_decimal(settings.monthly_employer_match)
        real_estate = _to_decimal(settings.monthly_real_estate_contribution)
        liabilities_payment = _to_decimal(settings.monthly_liability_payment)
        mortgage_payment = _to_decimal(settings.monthly_mortgage_payment)

        balances = {
            "cash": _to_decimal(start["cash"]),
            "taxable": _to_decimal(start["taxable"]),
            "retirement": _to_decimal(start["retirement"]),
            "real_estate_equity": _to_decimal(start["real_estate_equity"]),
            "liabilities": _to_decimal(start["liabilities"]),
        }
        # C-7: equity = projected value - remaining mortgage, measured from
        # today's equity so the first point matches the starting snapshot.
        start_equity = balances["real_estate_equity"]
        start_value = property_value = _to_decimal(start.get("real_estate_value"))
        # Amortize the full loans with the full payment; equity subtracts the
        # owned share, which (one rate, payment split by balance) shrinks in
        # the same proportion as the total.
        start_mortgage = mortgage = _to_decimal(start.get("mortgage_balance"))
        start_full = full_mortgage = _to_decimal(start.get("mortgage_full_balance", start_mortgage))
        mortgage_grows = False
        # The payment covers every linked loan. If the projection ever carries
        # only some of them, it gets their share of the payment.
        all_full = _to_decimal(start.get("all_mortgages_full_balance", start_full))
        if all_full > start_full and all_full > 0:
            mortgage_payment = mortgage_payment * start_full / all_full

        rates = {
            "cash": monthly_growth_rate(settings.cash_return_rate),
            "taxable": monthly_growth_rate(settings.taxable_return_rate),
            "retirement": monthly_growth_rate(settings.retirement_return_rate),
            "real_estate_value": monthly_growth_rate(settings.real_estate_return_rate),
            "liabilities": monthly_interest_rate(settings.liability_interest_rate),
            "mortgage": monthly_interest_rate(settings.mortgage_interest_rate),
        }

        points = []
        yearly_rows = []
        start_month = local_today().replace(day=1)

        def append_point(index: int) -> None:
            # Label with the real calendar month: index 0 is the current month,
            # not January.
            month_date = start_month + relativedelta(months=index)
            year_value = month_date.year
            month_value = month_date.month
            net_worth = (
                balances["cash"]
                + balances["taxable"]
                + balances["retirement"]
                + balances["real_estate_equity"]
                - balances["liabilities"]
            )
            point = {
                "label": f"{year_value}-{month_value:02d}",
                "cash": balances["cash"],
                "taxable": balances["taxable"],
                "retirement": balances["retirement"],
                "real_estate_equity": balances["real_estate_equity"],
                "liabilities": balances["liabilities"],
                "mortgage_balance": mortgage,
                "net_worth": net_worth,
            }
            points.append(point)
            if index == 0 or month_value == 12 or index == months:
                yearly_rows.append(
                    {
                        "label": "Today" if index == 0 else str(year_value),
                        **point,
                    }
                )

        added_equity = Decimal("0.00")
        append_point(0)
        for month_index in range(1, months + 1):
            balances["cash"] = balances["cash"] * (Decimal(1) + rates["cash"]) + cash
            balances["taxable"] = balances["taxable"] * (Decimal(1) + rates["taxable"]) + taxable
            balances["retirement"] = (
                balances["retirement"] * (Decimal(1) + rates["retirement"])
                + retirement
                + employer_match
            )
            property_value = property_value * (Decimal(1) + rates["real_estate_value"])
            # The mortgage payment (one total, split across the linked loans in
            # proportion to their balances, which at one rate is the same as
            # paying down their sum) plus the real-estate contribution as extra
            # principal. With no payment the balance is held flat, as before.
            extra = real_estate
            if full_mortgage > 0 and (mortgage_payment > 0 or extra > 0):
                if mortgage_payment > 0:
                    interest = full_mortgage * rates["mortgage"]
                    mortgage_grows = mortgage_grows or mortgage_payment < interest
                    full_mortgage = full_mortgage + interest - mortgage_payment
                full_mortgage -= extra
                extra = Decimal("0.00")
                if full_mortgage < 0:
                    extra = -full_mortgage  # paid off: the rest of the extra stays in equity
                    full_mortgage = Decimal("0.00")
                mortgage = start_mortgage * full_mortgage / start_full if start_full else Decimal("0.00")
            added_equity += extra
            balances["real_estate_equity"] = (
                start_equity + (property_value - start_value) + (start_mortgage - mortgage) + added_equity
            )
            balances["liabilities"] = max(
                Decimal("0.00"),
                balances["liabilities"] * (Decimal(1) + rates["liabilities"]) - liabilities_payment,
            )
            append_point(month_index)

        return {
            "starting_snapshot": start,
            "projection_points": points,
            "chart_points": [
                {
                    "label": point["label"],
                    "net_worth": float(point["net_worth"]),
                    "liabilities": float(point["liabilities"]),
                }
                for point in points
            ],
            "ending_snapshot": points[-1],
            "yearly_rows": yearly_rows,
            "summary": {
                "years": years,
                "ending_net_worth": points[-1]["net_worth"],
                "ending_assets": (
                    points[-1]["cash"]
                    + points[-1]["taxable"]
                    + points[-1]["retirement"]
                    + points[-1]["real_estate_equity"]
                ),
                "ending_liabilities": points[-1]["liabilities"],
                "ending_mortgage_balance": points[-1]["mortgage_balance"],
                # The payment doesn't cover the interest, so the balance grows.
                "mortgage_grows": mortgage_grows,
                "monthly_contributions_total": cash + taxable + retirement + employer_match + real_estate,
            },
        }
