"""Deterministic monthly cash-flow model; all monetary operations use Decimal.

This is an explicit-assumption comparison, not an eligibility or tax-return engine.
See docs/military-career-v1.md for supported rules and limitations.
"""
from decimal import Decimal, ROUND_HALF_UP, ROUND_CEILING
from functools import lru_cache

from app.services.military_career_inputs import CareerInputs
from app.services.military_pay import TABLE_YEAR, basic_pay as table_pay

D = Decimal
ZERO = D(0)
ONE = D(1)
TWELVE = D(12)


def months(years):
    return int((D(years) * TWELVE).to_integral_value(rounding=ROUND_HALF_UP))


@lru_cache(maxsize=16384)
def factor(rate, month):
    return (ONE + rate / 100) ** (D(month) / TWELVE)


def money(value):
    return float(value.quantize(D("0.01")))


def brs_match(basic, employee):
    """The first 3% is matched fully, the next 2% at half."""
    return min(employee, basic * D(".03")) + min(max(ZERO, employee - basic * D(".03")), basic * D(".02")) / 2


def project(inputs: CareerInputs, scenario, include_months: bool = True):
    p, b, a, military = inputs.profile, inputs.baseline, inputs.assumptions, inputs.military
    count = months(p.horizon_age - p.age)
    exit_month = months(scenario.exit_years)
    job_month = exit_month + scenario.gap_months
    bonus_month = months(military.bonus_years)
    liquid = b.liquid - b.brokerage
    brokerage = b.brokerage
    traditional = b.retirement * b.traditional_pct / 100
    roth = b.retirement - traditional
    equity, debt = b.equity, b.debt
    unvested = ZERO
    table_mode = military.pay_mode == "table"
    pay_service = p.pay_service_years if p.pay_service_years is not None else p.service_years
    promotion_months = [(int(((event.service_years - pay_service) * 12).to_integral_value(rounding=ROUND_CEILING)), event.grade) for event in scenario.promotions]

    def grade_at(month):
        grade = p.rank
        for start, next_grade in promotion_months:
            if month >= start:
                grade = next_grade
        return grade

    def basic_at(month):
        if table_mode:
            year = inputs.as_of.year + (inputs.as_of.month - 1 + month) // 12
            pay = table_pay(grade_at(month), pay_service + D(month) / 12, p.service_years + D(month) / 12)
            return pay * (ONE + a.pay_growth / 100) ** (year - TABLE_YEAR)
        pay = military.basic_pay * factor(a.pay_growth, month)
        if month >= months(military.promotion_years):
            pay *= ONE + military.promotion_raise / 100
        return pay

    pension_base = ZERO
    if scenario.path == "Active retirement":
        historical = military.historical_basic_pay or (basic_at(0) if table_mode else ZERO)
        pay_history = [historical] * min(36, months(p.service_years))
        pay_history.extend(basic_at(month) for month in range(exit_month))
        high36 = scenario.high36_override or (sum(sorted(pay_history, reverse=True)[:36], ZERO) / 36)
        multiplier = D(".02") if p.retirement_system == "BRS" else D(".025")
        pension_base = high36 * multiplier * (p.service_years + D(exit_month) / 12)
    cumulative_shortfall = ZERO
    cumulative_real_shortfall = ZERO
    first_shortfall_age = None
    calendar_year = inputs.as_of.year
    ytd = a.contributed_ytd
    warnings = []
    if table_mode and not military.historical_basic_pay and exit_month < 36 and scenario.path == "Active retirement" and not scenario.high36_override:
        warnings.append("High-36 includes an estimated prior-pay average using today's rate. Enter your actual historical average or a high-36 override for a near-term retirement.")
    if not table_mode and scenario.promotions:
        warnings.append("Promotion timelines apply only in automatic table mode. This saved manual-pay path uses its amount, growth rate and legacy promotion percentage.")
    if scenario.path == "Guard/Reserve" or p.component != "Active duty":
        warnings.append("Guard/Reserve: pension and additional duty income are manual estimates; points, qualifying years, matching and eligibility are not calculated.")
    if scenario.sbp_pct:
        warnings.append("Survivor coverage premium is deducted; survivor benefits are outside this single-lifetime projection.")
    bonus_earned = bonus_month < exit_month and bonus_month + months(military.bonus_obligation) <= exit_month
    if military.bonus and not bonus_earned:
        warnings.append("Future bonus excluded: this path leaves before payment or completion of its additional service obligation.")
    totals_keys = ("earnings", "allowances", "bonus", "pension", "other_income", "tax", "health", "spending",
                   "debt_payment", "employee", "employer", "brokerage_target", "brokerage_contribution",
                   "brokerage_unfunded", "brokerage_withdrawal", "withdrawals", "surplus", "shortfall")
    annual = dict.fromkeys(totals_keys, ZERO)
    rows = []
    monthly_rows = []

    def snapshot(index):
        discount = factor(a.inflation, index)
        net_worth = liquid + brokerage + traditional + roth + equity - debt
        pay_month = max(0, index - 1)
        balances = {"liquid": liquid + brokerage, "cash": liquid, "brokerage": brokerage,
                    "traditional": traditional, "roth": roth, "equity": equity,
                    "debt": debt, "net_worth": net_worth, "cumulative_shortfall": cumulative_shortfall}
        balances["basic_pay"] = basic_at(pay_month) if pay_month < exit_month else ZERO
        real = {k: money(v / discount) for k, v in balances.items()}
        real["cumulative_shortfall"] = money(cumulative_real_shortfall)
        return dict(month=index, age=float(p.age + D(index) / 12),
                    grade=grade_at(pay_month) if pay_month < exit_month else "—",
                    nominal={k: money(v) for k, v in balances.items()},
                    real=real)

    rows.append({**snapshot(0), "label": "Today", "flow": {k: 0 for k in totals_keys}, "real_flow": {k: 0 for k in totals_keys}})
    real_annual = dict.fromkeys(totals_keys, ZERO)
    for m in range(count):
        age = p.age + D(m) / 12
        service = p.service_years + D(m) / 12
        in_service = m < exit_month
        year = inputs.as_of.year + (inputs.as_of.month - 1 + m) // 12
        if year != calendar_year:
            calendar_year, ytd = year, ZERO
        annual_cap = a.contribution_limit * factor(a.limit_growth, 12 * (year - inputs.as_of.year))
        inflation = factor(a.inflation, m)
        # Realize growth before end-of-month cash flows.
        liquid *= factor(a.liquid_return, 1)
        brokerage *= factor(a.brokerage_return, 1)
        traditional *= factor(a.retirement_return, 1)
        roth *= factor(a.retirement_return, 1)
        unvested *= factor(a.retirement_return, 1)
        equity *= factor(a.equity_growth, 1)
        debt *= ONE + b.debt_apr / 1200
        debt_paid = min(debt, b.debt_payment)
        debt -= debt_paid
        if service >= 2:
            traditional += unvested
            unvested = ZERO
        elif not in_service:
            unvested = ZERO

        basic = basic_at(m)

        bonus = military.bonus if bonus_earned and m == bonus_month else ZERO
        wages = (basic + military.special_pay * inflation) if in_service else ZERO
        allowances = (military.bah + military.bas) * inflation if in_service else ZERO
        civilian_pay = ZERO
        if m >= job_month and age < scenario.work_end_age:
            civilian_pay = scenario.salary / 12 * factor(a.inflation, job_month) * factor(scenario.salary_growth, m - job_month)
        reserve = ZERO
        if not in_service and scenario.path == "Guard/Reserve" and age < scenario.reserve_end_age:
            reserve = scenario.reserve_income / 12 * inflation
        pension = ZERO
        if not in_service and scenario.path == "Active retirement":
            pension = pension_base * factor(a.pension_cola, m - exit_month)
        elif not in_service and scenario.path == "Guard/Reserve" and age >= scenario.reserve_pension_age:
            start = max(0, months(scenario.reserve_pension_age - p.age))
            pension = scenario.reserve_pension * factor(a.inflation, start) * factor(a.pension_cola, m - start)
        pension *= ONE - scenario.sbp_pct / 100
        contribution_base = basic if in_service else civilian_pay
        pct = military.tsp_pct if in_service else scenario.civilian_contribution_pct
        employee = min(contribution_base * pct / 100, max(ZERO, annual_cap - ytd))
        ytd += employee
        employee_traditional = employee * a.contribution_traditional_pct / 100
        traditional += employee_traditional
        roth += employee - employee_traditional
        employer = ZERO
        if in_service and p.component == "Active duty" and p.retirement_system == "BRS" and service < 26:
            automatic = basic / 100 if service >= D(2) / 12 else ZERO
            matching = brs_match(basic, employee) if service >= 2 else ZERO
            if service < 2:
                unvested += automatic
            else:
                employer = automatic + matching
        elif not in_service:
            employer = min(employee, civilian_pay * scenario.civilian_match_pct / 100)
        traditional += employer
        tax_rate = a.military_tax if in_service else a.civilian_tax
        taxable_wages = wages + civilian_pay + reserve + bonus
        taxes = max(ZERO, taxable_wages - employee_traditional) * tax_rate / 100
        taxes += taxable_wages * a.payroll_tax / 100 + pension * a.pension_tax / 100
        other = scenario.spouse_net * inflation if age < scenario.spouse_end_age else ZERO
        if age >= a.social_security_age:
            other += a.social_security_net * inflation
        healthcare = scenario.health_active if in_service else scenario.health_civilian
        if age >= 65:
            healthcare = scenario.health_medicare
        healthcare *= factor(a.health_growth, m)
        spending = (scenario.spending if in_service else scenario.civilian_spending) * inflation
        if m == exit_month:
            spending += scenario.transition_cost * inflation
        surplus = taxable_wages + allowances + pension + other - taxes - healthcare - spending - debt_paid - employee
        brokerage_pct = scenario.military_brokerage_pct if in_service else scenario.civilian_brokerage_pct
        brokerage_target = contribution_base * brokerage_pct / 100
        brokerage_contribution = min(brokerage_target, max(ZERO, surplus))
        brokerage += brokerage_contribution
        surplus -= brokerage_contribution
        brokerage_withdrawal = ZERO
        withdrawals = shortfall = withdrawal_tax = ZERO
        if surplus >= 0:
            liquid += surplus
        else:
            needed = -surplus
            cash_used = min(liquid, needed)
            liquid -= cash_used
            needed -= cash_used
            brokerage_withdrawal = min(brokerage, needed)
            brokerage -= brokerage_withdrawal
            needed -= brokerage_withdrawal
            # Proportional retirement withdrawals, with explicit tax rate and no early access.
            if needed and age >= a.withdrawal_age and traditional + roth:
                total = traditional + roth
                trad_share = traditional / total
                after_tax_fraction = ONE - trad_share * a.pension_tax / 100
                withdrawals = min(total, needed / after_tax_fraction)
                withdrawal_tax = withdrawals * trad_share * a.pension_tax / 100
                traditional -= withdrawals * trad_share
                roth -= withdrawals * (ONE - trad_share)
                taxes += withdrawal_tax
                needed = max(ZERO, needed - withdrawals + withdrawal_tax)
            shortfall = needed
            cumulative_shortfall += shortfall
            cumulative_real_shortfall += shortfall / factor(a.inflation, m + 1)
            if shortfall > D(".01") and first_shortfall_age is None:
                first_shortfall_age = float(age)
        flow = dict(earnings=wages + civilian_pay + reserve, allowances=allowances, bonus=bonus, pension=pension,
                    other_income=other, tax=taxes, health=healthcare, spending=spending, debt_payment=debt_paid,
                    employee=employee, employer=employer, withdrawals=withdrawals,
                    brokerage_target=brokerage_target, brokerage_contribution=brokerage_contribution,
                    brokerage_unfunded=brokerage_target - brokerage_contribution,
                    brokerage_withdrawal=brokerage_withdrawal,
                    surplus=surplus - withdrawal_tax, shortfall=shortfall)
        for key, value in flow.items():
            annual[key] += value
            real_annual[key] += value / factor(a.inflation, m + 1)
        if include_months:
            label_month = (inputs.as_of.month - 1 + m) % 12 + 1
            point = {**snapshot(m + 1), "label": f"{year}-{label_month:02d}",
                     "flow": {k: money(v) for k, v in flow.items()},
                     "real_flow": {k: money(v / factor(a.inflation, m + 1)) for k, v in flow.items()}}
            monthly_rows.append(point)
        if (m + 1) % 12 == 0 or m + 1 == count:
            rows.append({**snapshot(m + 1), "label": f"Year {(m // 12) + 1}",
                         "flow": {k: money(v) for k, v in annual.items()},
                         "real_flow": {k: money(v) for k, v in real_annual.items()}})
            annual = dict.fromkeys(totals_keys, ZERO)
            real_annual = dict.fromkeys(totals_keys, ZERO)
    if first_shortfall_age is not None:
        warnings.append("Unfunded spending occurs: asset projections do not pay these shortfalls or assume new borrowing. This path is not fully funded.")
    pension_start_month = exit_month if scenario.path == "Active retirement" else max(0, months(scenario.reserve_pension_age - p.age))
    monthly_pension = pension_base if scenario.path == "Active retirement" else (
        scenario.reserve_pension * factor(a.inflation, pension_start_month) if scenario.path == "Guard/Reserve" else ZERO)
    monthly_pension *= ONE - scenario.sbp_pct / 100
    # Monthly rows are ~92% of the response (1.9 MB for two 60-year paths) and
    # only the Monthly details view uses them (ROADMAP PERF-6).
    return {"name": scenario.name, "path": scenario.path, "rows": rows,
            **({"months": monthly_rows} if include_months else {}),
            "pension_at_retirement": money(pension_base * (ONE - scenario.sbp_pct / 100)),
            "pension_start_age": float(p.age + D(pension_start_month) / 12) if monthly_pension else None,
            "monthly_pension_nominal": money(monthly_pension),
            "monthly_pension_real": money(monthly_pension / factor(a.inflation, pension_start_month)),
            "first_shortfall_age": first_shortfall_age, "warnings": warnings}


def compare(inputs: CareerInputs, include_months: bool = True):
    return {"version": inputs.version, "as_of": str(inputs.as_of),
            "pay_table_year": inputs.pay_table_year, "pay_mode": inputs.military.pay_mode,
            "scenarios": [project(inputs, s, include_months) for s in inputs.scenarios]}
