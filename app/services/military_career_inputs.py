"""Shared form metadata and validation for the assumption-based career model."""
from datetime import date
from decimal import Decimal, ROUND_CEILING
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, create_model, model_validator
from app.services.military_pay import GRADES, TABLE_YEAR, basic_pay


def number(key, label, default=None, minimum=0, maximum=10_000_000, help="", step="any"):
    return dict(key=key, label=label, default=default, min=minimum, max=maximum,
                help=help, type="number", step=step)


def text(key, label, options=None, help=""):
    return dict(key=key, label=label, default="", type="select" if options else "text",
                options=options, help=help)


PROFILE_FIELDS = [
    text("branch", "Branch", ["Army", "Navy", "Air Force", "Marine Corps", "Space Force", "Coast Guard", "Other"]),
    text("component", "Current component", ["Active duty", "Guard", "Reserve"], "Automatic longevity pension calculations require active duty. Guard/Reserve profiles use explicit pension estimates."),
    text("rank", "Current pay grade", GRADES, "Used to look up basic pay. Choose an O-1E/O-2E/O-3E grade only if you qualify for prior enlisted/warrant pay."),
    number("age", "Current age (years)", maximum=90),
    number("service_years", "Creditable service so far (years)", maximum=45, help="For active duty, retirement service credit. Partial years are allowed."),
    {**number("pay_service_years", "Years of service for pay, if different", maximum=45,
              help="Optional: pay longevity can differ from retirement credit. Leave blank to use creditable service above."), "optional": True},
    text("retirement_system", "Retirement system", ["BRS", "High-36"], "Other retirement systems are not supported in this version."),
    text("duty_location", "Duty location", help="Context only; enter your allowance and expenses explicitly."),
    text("legal_residence", "State of legal residence", help="Context only; set effective tax assumptions below."),
    {**text("filing_status", "Household / filing status", ["Single", "Married filing jointly", "Married filing separately", "Head of household"], "Context only; tax brackets and dependent credits are not calculated automatically."), "optional": True},
    number("dependents", "Dependents", 0, maximum=20, step="1", help="Context only; include their expenses and coverage in household inputs."),
    number("horizon_age", "Project through age", 95, minimum=19, maximum=110),
]

BASELINE_FIELDS = [
    number("liquid", "Cash + taxable investments ($)", 0, help="Review imported balances. Only include assets available to fund spending."),
    number("brokerage", "Of the total above, taxable brokerage ($)", 0, help="Included in cash + taxable investments, not added again. The remainder earns the cash return. Review linked-account classifications."),
    number("retirement", "Retirement accounts ($)", 0),
    number("traditional_pct", "Traditional share of retirement balances (%)", 100, maximum=100, help="Assumption: account feeds do not identify Roth versus traditional balances."),
    number("equity", "Property equity / other illiquid assets ($)", 0, minimum=-100_000_000, maximum=100_000_000),
    number("debt", "Other debt, excluding property-linked mortgages ($)", 0),
    number("debt_payment", "Monthly payment on this other debt ($)", 0, help="Exclude this payment from living expenses. Mortgage payments belong in living expenses."),
    number("debt_apr", "Other debt interest rate (%)", 5, maximum=50),
]

ASSUMPTION_FIELDS = [
    number("inflation", "Annual inflation (%)", 2.5, maximum=15),
    number("liquid_return", "Cash / unallocated assets annual return after taxes and fees (%)", 4, minimum=-50, maximum=30, help="Applies to accessible assets outside the separate brokerage balance. Older saved comparisons retain their original blended return here."),
    number("brokerage_return", "Taxable brokerage annual return after taxes and fees (%)", 6, minimum=-50, maximum=30, help="An assumption, not a forecast. Include dividend and realized-gain tax drag; sale taxes are not calculated separately."),
    number("retirement_return", "Retirement annual return after fees (%)", 6, minimum=-50, maximum=30),
    number("equity_growth", "Annual equity growth assumption (%)", 0, minimum=-30, maximum=20, help="Simplified equity growth, not property appreciation or mortgage amortization."),
    number("pay_growth", "Future annual military pay-table raise (%)", 3, maximum=15, help="Table mode applies this each January after 2026. Longevity and promotions are additional automatic table changes. Manual mode retains its original continuous growth assumption."),
    number("pension_cola", "Annual pension COLA (%)", 2.5, maximum=15),
    number("health_growth", "Annual healthcare cost growth (%)", 4, maximum=20),
    number("contribution_limit", "Annual employee TSP / 401(k) limit ($)", 24500, maximum=100000, help="2026 standard limit. Set a different limit for catch-up eligibility; no automatic catch-up rules."),
    number("limit_growth", "Annual contribution limit growth assumption (%)", 2.5, maximum=15),
    number("contributed_ytd", "Employee retirement contributions already made this calendar year ($)", 0, maximum=100000),
    number("contribution_traditional_pct", "Traditional share of new employee contributions (%)", 100, maximum=100),
    number("payroll_tax", "Effective payroll tax on wages (%)", 7.65, maximum=20, help="Approximation; wage caps and additional Medicare tax are not calculated."),
    number("military_tax", "Effective income tax on military taxable pay (%)", 15, maximum=60, help="Combined federal/state/local, excluding payroll taxes. Allowances are excluded."),
    number("civilian_tax", "Effective income tax on civilian taxable pay (%)", 22, maximum=60),
    number("pension_tax", "Effective income tax on pension / traditional withdrawals (%)", 15, maximum=60),
    number("withdrawal_age", "Retirement account withdrawal age", 59.5, minimum=59.5, maximum=75, help="No early-withdrawal exceptions or required minimum distributions in this version."),
    number("social_security_age", "Social Security start age", 67, minimum=62, maximum=70),
    number("social_security_net", "Monthly household Social Security, after tax ($ today)", 0, help="Enter your own estimate; no benefit calculation from earnings history."),
]

MILITARY_FIELDS = [
    {**text("pay_mode", "How to calculate basic pay", ["table", "manual"], "Table: automatic 2026 DFAS rates by grade and longevity. Manual: use your own amount and legacy promotion percentage."), "default": "manual"},
    number("basic_pay", "Manual monthly basic pay override ($)", 0, help="Used only in manual mode. Table mode computes this automatically."),
    number("historical_basic_pay", "Prior 36 months: average monthly basic pay ($)", 0, help="For pension history before today. Zero in table mode estimates this using today's table pay; enter your actual average if retirement is less than three years away."),
    number("bah", "Monthly tax-exempt housing allowance ($)", 0),
    number("bas", "Monthly tax-exempt subsistence allowance ($)", 0),
    number("special_pay", "Monthly taxable special pay ($)", 0),
    number("tsp_pct", "Employee TSP contribution (% of basic pay)", 5, maximum=100),
    number("promotion_years", "Promotion in how many years?", 0, maximum=40, help="One optional future promotion; use zero raise to disable."),
    number("promotion_raise", "Additional basic pay increase at promotion (%)", 0, maximum=100),
    number("bonus_years", "Continuation / retention bonus in how many years?", 0, maximum=40),
    number("bonus", "Future gross bonus ($)", 0, help="Only future, confirmed or hypothetical payments. Already received bonuses are in current balances."),
    number("bonus_obligation", "Additional service required after bonus (years)", 0, maximum=10, help="Bonus is included only if the scenario completes this obligation."),
    number("commitment_years", "Existing service obligation remaining (years)", 0, maximum=20),
    text("commitment_notes", "Service commitment details", help="Context only; the numeric remaining obligation enforces the earliest modeled separation."),
    text("education_notes", "GI Bill / education benefits", help="Context only. Enter net education costs in the transition-cost field; eligibility and transfer obligations are not automated."),
]

SCENARIO_FIELDS = [
    text("name", "Scenario name"),
    text("path", "Path", ["Active retirement", "Civilian", "Guard/Reserve"]),
    number("exit_years", "Years from now until leaving service", maximum=45, help="The total years of service at departure is shown below. Partial years are rounded to months."),
    number("high36_override", "Projected high-36 monthly basic pay override ($ at retirement)", 0, help="Zero uses modeled basic pay plus the approximate historical pay average."),
    number("sbp_pct", "Pension deducted for survivor coverage (%)", 0, maximum=15, help="Cost only; survivor income and mortality events are not modeled."),
    text("civilian_career", "Civilian career", help="Context for the salary assumptions."),
    text("civilian_location", "Civilian location / state", help="Context only; adjust expenses, healthcare and effective taxes explicitly."),
    number("salary", "Annual civilian starting salary ($ today)", 0, help="Zero means no civilian job. Salary is inflation-adjusted until the job starts."),
    number("salary_growth", "Annual civilian salary growth after starting (%)", 3, maximum=20),
    number("gap_months", "Months before starting civilian work", 0, maximum=120, step="1"),
    number("work_end_age", "Stop civilian work at age", 65, minimum=18, maximum=95),
    number("civilian_contribution_pct", "Employee civilian retirement contribution (%)", 5, maximum=100),
    number("military_brokerage_pct", "Brokerage while serving (% of basic pay)", 0, maximum=100, help="After-tax contribution target, in addition to TSP. Excludes allowances, special pay and bonuses. Limited to surplus after expenses and retirement contributions."),
    number("civilian_brokerage_pct", "Brokerage after leaving (% of gross salary)", 0, maximum=100, help="After-tax contribution target, in addition to 401(k). Excludes pension and Reserve income. Limited to monthly surplus; pauses when there is no civilian salary."),
    number("civilian_match_pct", "Employer dollar-for-dollar match up to salary (%)", 4, maximum=25, help="Assumes immediate vesting and no true-up. Government contributions are modeled as traditional."),
    number("spouse_net", "Monthly spouse income after taxes and deductions ($ today)", 0, help="Include net spendable income only; spouse retirement saving is not projected separately."),
    number("spouse_end_age", "Your age when spouse income stops", 65, minimum=18, maximum=100),
    number("spending", "Monthly living expenses while in current service ($ today)", help="Include housing, childcare and mortgage payments; exclude healthcare, modeled other debt and investments."),
    number("civilian_spending", "Monthly living expenses after leaving ($ today)", help="Include housing, childcare and mortgage payments; exclude separately modeled healthcare and other debt."),
    number("health_active", "Monthly household healthcare while serving ($ today)", 0),
    number("health_civilian", "Monthly household healthcare after leaving ($ today)", 600, help="Premiums plus expected out-of-pocket, dental and vision. Use retiree costs for a retirement path."),
    number("health_medicare", "Monthly household healthcare at age 65+ ($ today)", 700, help="Include applicable Medicare and supplemental coverage costs; eligibility is not inferred."),
    number("transition_cost", "One-time net moving / education / job-search cost ($ today)", 0),
    number("reserve_income", "Annual gross Reserve duty income ($ today)", 0, help="Guard/Reserve path only. Use net additional earnings after any civilian earnings displaced by duty."),
    number("reserve_end_age", "End Reserve duty at age", 50, minimum=18, maximum=95),
    number("reserve_pension", "Estimated monthly Reserve pension ($ today)", 0, help="Manual estimate only; use your official points-based estimate. Eligibility is not calculated."),
    number("reserve_pension_age", "Reserve pension start age", 60, minimum=38, maximum=75),
]

GROUPS = [("profile", "Military profile & household", PROFILE_FIELDS),
          ("baseline", "Starting finances", BASELINE_FIELDS),
          ("military", "Military pay & commitments", MILITARY_FIELDS),
          ("assumptions", "Taxes, growth & retirement assumptions", ASSUMPTION_FIELDS)]


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False, str_max_length=500, validate_default=True)


def form_model(name, fields):
    definitions = {}
    for f in fields:
        if f["type"] == "number":
            kind = int if f["step"] == "1" else Decimal
            if f.get("optional"):
                kind = kind | None
            definitions[f["key"]] = (kind, Field(default=f["default"] if f["default"] is not None or f.get("optional") else ...,
                                                  ge=f["min"], le=f["max"]))
        elif f.get("options"):
            # Legacy comparisons stored a free-text rank. Preserve that label in
            # manual mode; table mode validates supported grades below.
            choices = f["options"] + ([""] if f.get("optional") else [])
            definitions[f["key"]] = (str if f["key"] == "rank" else Literal[tuple(choices)], f["default"] if f.get("optional") else (f["default"] or ...))
        else:
            definitions[f["key"]] = (str, f["default"])
    return create_model(name, __base__=StrictModel, **definitions)


Profile = form_model("CareerProfile", PROFILE_FIELDS)
Baseline = form_model("CareerBaseline", BASELINE_FIELDS)
Military = form_model("CareerMilitary", MILITARY_FIELDS)
Assumptions = form_model("CareerAssumptions", ASSUMPTION_FIELDS)
class Promotion(StrictModel):
    grade: Literal[tuple(GRADES)]
    service_years: Decimal = Field(ge=0, le=60)


class Scenario(form_model("CareerScenarioFields", SCENARIO_FIELDS)):
    promotions: list[Promotion] = Field(default_factory=list, max_length=20)


class CareerInputs(StrictModel):
    version: Literal[1, 2] = 1
    pay_table_year: Literal[2026] = TABLE_YEAR
    name: str = Field(default="Military career comparison", min_length=1, max_length=100)
    as_of: date
    profile: Profile
    baseline: Baseline
    military: Military
    assumptions: Assumptions
    scenarios: list[Scenario] = Field(min_length=2, max_length=4)

    @model_validator(mode="after")
    def validate_timeline(self):
        p = self.profile
        if self.baseline.brokerage > self.baseline.liquid:
            raise ValueError("Starting brokerage must not exceed the cash + taxable investments total that includes it.")
        if p.age < 18 or p.age < p.service_years + 16:
            raise ValueError("Age and service credit must describe an adult who entered service at age 16 or later.")
        if p.horizon_age <= p.age:
            raise ValueError("Projection end age must be later than current age.")
        if self.assumptions.contributed_ytd > self.assumptions.contribution_limit:
            raise ValueError("Contributions already made exceed the entered annual contribution limit.")
        pay_years = p.pay_service_years if p.pay_service_years is not None else p.service_years
        if self.military.pay_mode == "table":
            if p.component != "Active duty":
                raise ValueError("Automatic monthly basic pay currently supports active duty. Choose manual pay for a Guard/Reserve profile; full monthly pay is not drill pay.")
            if self.as_of.year < TABLE_YEAR:
                raise ValueError("The 2026 pay table cannot be used for a baseline before 2026. Choose manual pay for older comparisons.")
            basic_pay(p.rank, pay_years, p.service_years)
        names = [s.name.strip() for s in self.scenarios]
        if any(not n for n in names) or len(set(names)) != len(names):
            raise ValueError("Give each scenario a distinct nonempty name.")
        for s in self.scenarios:
            previous = pay_years
            previous_month = 0
            grades = {p.rank}
            for promotion in s.promotions:
                promotion_month = int(((promotion.service_years - pay_years) * 12).to_integral_value(rounding=ROUND_CEILING))
                if promotion.service_years <= previous or promotion_month <= previous_month:
                    raise ValueError(f"{s.name}: enter future promotions in increasing service-year order, at least one modeled month apart.")
                if promotion.grade in grades:
                    raise ValueError(f"{s.name}: each promotion must introduce a different grade.")
                basic_pay(promotion.grade, promotion.service_years)
                previous, previous_month = promotion.service_years, promotion_month
                grades.add(promotion.grade)
            if s.exit_years < self.military.commitment_years:
                raise ValueError(f"{s.name}: separation precedes the existing service obligation.")
            if p.age + s.exit_years > p.horizon_age:
                raise ValueError(f"{s.name}: leaving service must occur within the projection horizon.")
            if s.path == "Active retirement":
                if p.component != "Active duty":
                    raise ValueError(f"{s.name}: automatic active-duty retirement requires an active-duty profile.")
                if p.service_years + s.exit_years < 20:
                    raise ValueError(f"{s.name}: active-duty longevity retirement requires at least 20 creditable years.")
            if s.path == "Civilian" and p.component == "Active duty" and p.service_years + s.exit_years >= 20:
                raise ValueError(f"{s.name}: choose Active retirement to include a pension at 20+ years.")
            if s.path == "Guard/Reserve" and s.reserve_pension and s.reserve_pension_age < max(p.age + s.exit_years, s.reserve_end_age):
                raise ValueError(f"{s.name}: Reserve pension cannot start before leaving service and ending Reserve duty.")
        return self


def defaults(as_of, snapshot):
    result = {"version": 2, "pay_table_year": TABLE_YEAR, "name": "Military career comparison", "as_of": str(as_of)}
    for key, _, fields in GROUPS:
        result[key] = {f["key"]: f["default"] for f in fields}
    result["baseline"].update(snapshot)
    result["military"]["pay_mode"] = "table"
    result["scenarios"] = []
    for name, path in [("Stay to retirement", "Active retirement"), ("Leave for civilian work", "Civilian")]:
        scenario = {f["key"]: f["default"] for f in SCENARIO_FIELDS}
        scenario.update(name=name, path=path, promotions=[])
        result["scenarios"].append(scenario)
    return result
