# Military Career calculator

Updated September 25, 2026: automatic basic pay and per-path promotion timelines. Existing version-1 saved comparisons retain manual pay; new comparisons use version 2. No database migration is required.

Open **Military Career** in the sidebar (`/military-career/`). Enter personal facts on the page, or use **Load example** to explore explicitly illustrative data. All inputs remain editable. Charts, summary cards and annual/monthly tables recalculate together after a short typing pause. Invalid inputs mark existing results as out of date.

## Included

- Two to four named paths, with a shared household profile, financial baseline and economic assumptions. Duplicate a path to compare retirement dates or offers.
- Existing account totals from `PlanningService`, including holdings-valued manual investments and property equity without duplicated property-linked debt. Review accessibility and traditional/Roth split manually.
- Monthly active-duty compensation from a bundled 2026 DFAS pay table, tax-exempt allowances, special pay, multiple promotions per path and one future bonus with a service obligation. Existing obligations constrain separation.
- BRS/High-36 longevity pension after 20+ creditable active-duty years. Basic-pay history uses the entered prior average plus projected pay; an explicit high-36 override is available.
- BRS automatic contributions, matching tiers, two-year vesting of new automatic deposits, and the 26-year contribution cutoff. Month-based timing is approximate near eligibility boundaries. Opening retirement balances are assumed vested; projected unvested automatic contributions are excluded until vesting.
- Civilian work after separation or military retirement, job-search gap, salary growth, employee contributions and an immediately vested dollar-for-dollar employer match. Employee limits are shared across the military/civilian transition and reset by calendar year. Enter current-year contributions already made.
- A manual Guard/Reserve path with additional income, duty end age, pension estimate and pension start age. No points or eligibility engine.
- Spouse net income, household Social Security estimates, living costs, separate healthcare regimes, other-debt service, and transition/education costs.
- Separate traditional and Roth retirement balances, proportional withdrawals after the chosen access age, and a visible unfunded-spending ledger. No implied borrowing or negative cash balances.
- Nominal/today's-dollar views. Real annual cash flows sum discounted monthly flows. Pension is income and is never capitalized into investable wealth.
- Explicit save/load/copy of versioned input documents in the existing `app_settings` table under `military_career_v1:<uuid>` (the namespace is retained for compatibility). Loading preserves saved balance amounts, promotion timelines and as-of date; recalculation uses the installed engine. These are saved inputs, not immutable historical result archives.
- Balance refresh is a review step: select individual amounts to replace. Other overrides are preserved. Refresh restarts the projection as of today; recheck age, service credit and future event offsets when refreshing old scenarios.

## Pay tables and promotion timelines

1. Choose current pay grade and creditable service in **Your service & pay**. The current monthly rate appears immediately. An optional separate pay-service input accommodates longevity that differs from retirement credit.
2. Set **Leave at total service** in each path (e.g. 20). The UI converts this into the existing relative departure offset; saved comparisons remain compatible.
3. Add promotion rows such as O-4 at 10 years and O-5 at 16. These use total years for pay, not years from today. The timeline displays the future duration at each grade, capped at departure. Promotions after departure do not earn military pay or increase the pension.
4. Inspect the basic-pay chart and the grade/monthly-pay columns in the result tables. These use the same monthly engine as income, TSP contributions and the pension's highest-36-month average.

`app/services/military_pay.py` contains all 27 standard enlisted, warrant, officer and prior-enlisted-officer grade rows. Data is versioned at January 1, 2026 and reviewed against DFAS on September 25. No runtime network lookup is required. Unpublished grade/service combinations are rejected rather than substituted with zero. Published caps and the E-1 under-four-month rate are included; special senior-enlisted appointments and cadets require manual pay. Selecting O-1E/O-2E/O-3E is an assertion of eligibility, not an automatic eligibility finding.

Longevity thresholds apply at service anniversaries in this monthly model. Promotions begin in the first projected month on or after the entered service-year milestone. Actual day-level proration is not modeled. The annual raise assumption changes the entire 2026 table each January after 2026; future years are projections, not published rates. Longevity and grade changes are applied separately, so they are not counted again as generic growth.

For pay before the projection start, enter the actual prior-36-month average when relevant. If omitted in table mode, today's pay is an explicit approximation; near-term retirement results display a warning unless a high-36 override is entered. Historical pay tables and historical grade timelines are not reconstructed.

Existing saved comparisons open in manual mode and preserve the prior amount, continuous growth, and single percentage-based promotion. Switching to automatic mode is explicit. Manual mode ignores promotion timelines; automatic mode ignores the legacy percentage promotion and manual amount. Table mode currently requires an active-duty profile because full monthly pay must not be substituted for Guard/Reserve drill pay.

## Taxable brokerage contributions

Each path has separate targets for military service (% of basic pay, excluding allowances/special pay/bonuses) and civilian employment (% of gross salary, excluding pension/Reserve income). These are after-tax deposits in addition to TSP/401(k), with no retirement-contribution cap applied. Targets pause during job gaps and after civilian work ends. Actual deposits are limited to positive monthly surplus after taxes, living costs, healthcare, debt payments and employee retirement contributions. Existing assets are not drawn down to fund a target. Tables show targets, funded deposits, missed targets and brokerage withdrawals; missed targets are not unpaid spending.

Starting finances retain the combined cash + taxable total. The new brokerage field is a **subset** of that total, imported from the existing planning service's taxable account classification. It cannot exceed the total; review both when refreshing individual balances. Remaining assets earn the cash / unallocated return. Brokerage earns a separate deterministic after-tax/fee return (default 6%, editable, not a forecast). No separate cost-basis or capital-gains calculation is performed. Deficits use cash first, brokerage second, and eligible retirement withdrawals last.

Old saved comparisons default to zero separately tracked brokerage and zero new brokerage contributions, preserving their original blended return and results. Set the brokerage subset explicitly to split a legacy balance. New comparisons import the split. No schema migration is needed.

Duplicate a path and vary its brokerage targets to compare allocations. All surplus was already saved in the original model: contributions transfer money between cash and brokerage, not create additional net worth. Equal return assumptions produce equal total wealth; different returns change future wealth. The brokerage chart and nominal/real monthly/annual tables make both allocation and compounding visible.

## Deliberate limitations

Branch, location, filing status, dependents, career labels and education notes provide context; they do not perform benefit lookups. Basic pay now comes from grade and longevity, while allowances, effective tax rates, healthcare and expenses remain explicit inputs. The form labels explain this.

Taxes use effective federal/state/local income rates plus an effective payroll rate. Traditional employee contributions reduce modeled income-taxable wages, not payroll taxes. Allowances are excluded. Pension and traditional withdrawals use a separate effective income-tax rate. There are no tax brackets, wage caps, tax credits, catch-up age rules, separate employer annual-additions caps, RMDs, early-access exceptions, or VA offset rules. The standard employee contribution-limit default is $24,500 for 2026; future limit growth is an assumption. Check/change limits and rates for your circumstances.

Roth funds are assumed qualified at the selected withdrawal age. Returns are deterministic, and taxable returns are entered after tax/fees. Surplus funds the selected brokerage target first; remaining surplus accumulates as cash / unallocated assets. Unfunded expenses are not financed and must not be interpreted as a viable lifestyle supported by the shown assets. Net worth includes traditional accounts before withdrawal taxes and illiquid property equity.

Property equity grows at an explicit equity-growth rate, not a house-price rate. The model does not amortize mortgages, realize home-sale costs or plan property liquidation. Include mortgage payments in living expenses; the modeled other-debt balance excludes property-linked mortgages.

The active-duty pension engine does not determine statutory retirement eligibility beyond the modeled creditable-service threshold. Medical retirement, REDUX/Final Pay, full survivor benefits, pension lump-sum elections, federal civilian service-credit purchases, GI Bill eligibility/transfers, VA disability, overseas entitlements, multiple bonuses, and employer equity vesting are not automated. Do not treat labels/notes as modeled financial benefits.

Salary break-even solvers, stochastic simulations, immutable calculation archives and automated transaction-derived spending are planned extensions, not part of v1. Enter spending manually; importing a raw transaction average would risk counting transfers, debt payments and investments as living expenses.

## Rule references

Reviewed September 24, 2026:

- [DoD retirement overview](https://militarypay.defense.gov/Pay/Retirement/): BRS 2% and High-36 2.5% per creditable year; basic-pay pension base.
- [DoD BRS guide](https://militarypay.defense.gov/Portals/3/Documents/BlendedRetirementDocuments/A%20Guide%20to%20the%20Uniformed%20Services%20BRS%20December%202017.pdf?ver=2017-12-18-): automatic/matching contribution structure and eligibility.
- [IRS Publication 3](https://www.irs.gov/publications/p3): military allowance tax treatment.
- [IRS Publication 560](https://www.irs.gov/publications/p560): employee contribution limits.

Pay data reviewed September 25, 2026:

- [DFAS enlisted rates](https://www.dfas.mil/MilitaryMembers/payentitlements/Pay-Tables/Basic-Pay/EM/If/).
- [DFAS officer rates](https://www.dfas.mil/MilitaryMembers/payentitlements/Pay-Tables/Basic-Pay/CO/).
- [DFAS prior-enlisted officer rates](https://www.dfas.mil/militarymembers/payentitlements/Pay-Tables/Basic-Pay/CO_FE/).
- [DFAS warrant rates](https://www.dfas.mil/MilitaryMembers/payentitlements/Pay-Tables/Drill-Pay/Drill-Pay_WO/): monthly grade rows only, not the separately listed drill amounts.

## Validation

`python -m pytest tests/test_military_career.py -q` covers formula examples, timing, contributions, tax treatment, deficits, withdrawals, Reserve estimates, input validation, persistence statements and page rendering. Build assets with `npm run build:assets` after template/JavaScript styling changes. The feature uses existing authentication and origin-check middleware.
