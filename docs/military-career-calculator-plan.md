# Military career calculator: modeling and implementation plan

Draft: September 24, 2026. Planning only. All personal details and scenario choices will be entered in the calculator; no questionnaire in chat is required before implementation.

Implementation update: the initial assumption-based calculator is implemented. See [version 1 scope and limitations](military-career-v1.md) for the delivered subset and remaining extensions; this document remains the broader roadmap.

## Purpose

Compare household finances from today through a common lifetime horizon under different military career decisions. Answer:

- What civilian starting salary would make leaving financially comparable to staying?
- What changes if retirement is at 20, 24, or another eligible service year?
- How much spendable income, accessible savings, and retirement income does each path produce?
- Which uncertain assumptions could reverse the result?

Use the same starting assets, debts, market assumptions, and baseline lifestyle across scenarios. Model a civilian career after military retirement as well as after early separation. Show financial results alongside user-written quality-of-life considerations; do not turn the result into an automatic career recommendation.

## Scenario structure

1. Stay to an eligible retirement date, then optionally work in a civilian career.
2. Separate at a chosen date and start civilian employment, education, or a career break.
3. Separate from active duty and join Guard/Reserve while working as a civilian, if relevant.
4. Duplicate any scenario to compare promotion timelines, duty locations, retirement dates, or civilian offers.

Each scenario is an event timeline: promotions, moves, bonuses, separation, new employment, pension commencement, healthcare changes, Social Security, and household retirement. Use explicit dates and distinguish pay longevity, active service credit, and qualifying Reserve years. Already earned balances belong to all paths; previously received bonuses are not new future income.

## Variables to model

| Area | Inputs and behavior | Likely source |
| --- | --- | --- |
| Service profile | Branch, component, birth date, pay grade, pay entry date, retirement service credit, BRS/legacy plan, officer/enlisted status, retirement eligibility and obligations | User confirmation and service records |
| Military basic pay | Grade/years-of-service tables, promotion dates, annual pay raises, time-in-grade constraints | Versioned official tables plus assumptions |
| Allowances | BAH by location, grade and dependent status; BAS; government housing/meals; OHA/COLA and other relevant allowances; rate protection where applicable | Official tables and user-confirmed entitlements |
| Special pay | Aviation, sea, hazard, deployment and specialty pay; eligibility and start/end dates | User/LES and branch rules |
| Bonuses | Continuation pay, retention/reenlistment bonuses, payment installments, tax treatment, additional service commitment, possible recoupment | Branch/year policy and user elections |
| Military retirement | Plan, qualifying retirement date, highest 36 months of basic pay, credited service, COLA, Survivor Benefit Plan election/premium, pension start and survivor income | Official rules and service profile |
| TSP | Existing traditional/Roth balances, employee contribution schedule, automatic/matching contributions, vesting, annual limits and fees | Accounts plus user/statement detail |
| Civilian career | Start date, unemployment/training gap, starting salary, raises, promotions, bonuses, equity vesting/value assumptions, signing bonus and repayment terms, end date | Offers or scenario assumptions |
| Civilian benefits | 401(k)/403(b)/TSP eligibility, match formula/cap, vesting, pension if offered, employer HSA contribution, employee premiums, disability/life insurance | Employer benefit details |
| Healthcare | Household coverage, active duty/retiree/Reserve eligibility, premiums, deductibles, expected out-of-pocket spending, catastrophic stress case, dental/vision, Medicare transition | Current official costs, employer plan and household assumptions |
| Taxes | Filing status, dependents, military legal residence versus duty station, civilian residence, federal/state/local rules, payroll taxes, retirement exclusions, deductions and credits | User inputs and versioned rules |
| Household | Spouse/partner earnings and benefits by path, career disruption, children, childcare, education and dependent care | User assumptions and spending baseline |
| Housing/location | Rent/mortgage, property taxes, insurance, maintenance, utilities, relocation, home sale/purchase costs, rental conversion/vacancy | Existing property/debt data plus location assumptions |
| Spending | Recurring living costs, discretionary spending, annual irregular bills, category-specific inflation, transition costs and lifestyle changes | Reviewed 6–12 months of transactions/budgets |
| Assets/debts | Cash, taxable investments, retirement accounts, property, cost basis where known, mortgage/loan balances, APRs, payment schedules | Existing app with manual gaps |
| Long-term assumptions | Inflation, investment returns/fees, allocation, salary growth, pension COLA, healthcare inflation, longevity, discount rate and withdrawal order | Explicit user-editable assumptions |
| Later retirement | Civilian work end date, Social Security estimates and claim dates for each spouse, spending changes, retirement withdrawals and access restrictions | User benefit estimates and assumptions |
| Education/transition | GI Bill eligibility/remaining entitlement and intended use, transfer obligations, tuition assistance, leave sale/terminal leave, moving reimbursements, training and job-search expenses | User records and verified benefit rules |
| Disability/other benefits | Existing VA award or explicitly hypothetical case, start date, dependents, pension offsets/concurrent-receipt eligibility, Reserve drill-pay interaction | Confirmed award or separate sensitivity case |
| Guard/Reserve | Qualifying years, accumulated/future points, drill/annual training/activation income, retirement pay start age, healthcare by status/age, civilian income displaced by duty | Point statement, service assumptions and verified rules |

Do not require every field at setup. Show applicable sections and expose advanced inputs progressively. Unknown is distinct from zero; material missing details should make the result visibly provisional.

### Input fields and interaction requirements

Every personalization question belongs in the calculator. Users can enter, revisit, and change answers without returning to chat. Organize the form into these expandable sections:

| Section | Editable fields |
| --- | --- |
| Military profile | Branch, component, grade, birth date/age, service dates/credit, retirement system, current duty location and legal residence |
| Career paths | Separation date, retirement service-year target/date, Guard/Reserve option, civilian career and location, starting salary, promotion expectations, work after military retirement, final work end date |
| Household | Marital/filing status, dependents, spouse income and benefits for each path, spouse work end date, childcare and household spending |
| Compensation and benefits | Basic pay, allowances, special pay, bonuses, continuation-pay election, outstanding service commitments, healthcare, TSP/civilian contributions and matching, education benefits |
| Starting finances | Reviewed account balances and tax buckets, assets/debts, spending estimates, missing accounts and overrides |
| Projection assumptions | Inflation, returns, pay/salary growth, pension COLA, horizon, retirement income, healthcare growth, and scenario-specific adjustments |

Implementation must not require the developer to know the user's branch, rank, household details, or intended exit path in advance. Store shared profile/baseline inputs once and scenario-specific choices separately. Offer an explicit sample scenario for exploration, clearly separated from personal inputs; do not silently populate unprovided personal facts.

- Show precise number, currency, percentage, date, and selection controls with units and help text. Use optional sliders for bounded assumptions, synchronized with the corresponding numeric field.
- Recalculate charts, summary cards, and tables together after a short input debounce, without a page reload or an Update button. Provide accessible keyboard controls and a visible calculation/error status.
- Validate dependent fields and dates inline. If an entry is incomplete or invalid, identify the field and mark existing results as out of date instead of presenting them as the new calculation.
- Cancel or ignore obsolete calculation responses so rapid edits cannot replace newer results with older ones.
- Offer a side-by-side assumptions table for comparing and editing scenarios. Keep calculated output cells read-only and visually distinct from input cells.
- Provide synchronized wealth and cash-flow charts plus annual result tables, with an optional monthly detail view. Use the same calculation result for every view.
- Switching nominal/today's dollars or selecting scenarios must update all relevant charts, table headings, values, and summaries consistently.
- Support named scenario save/duplicate actions and distinguish unsaved edits from saved comparisons. Changing an input should not overwrite a saved scenario implicitly.
- Clearly identify values imported from accounts, manually entered facts, and future assumptions. Allow an explicit refresh of the financial baseline while preserving personal input overrides.

An input must either affect an implemented calculation or be explicitly labeled as context only/unsupported. For example, changing duty location must not appear to update BAH automatically unless a location-based allowance lookup is actually implemented. Missing rules for a selected component should produce a clear unsupported-case message, not an active-duty result with a different label.

## Rules that materially affect the comparison

- For standard longevity retirement, BRS uses a 2% multiplier per creditable year and legacy High-36 uses 2.5%, applied to average highest-36-month basic pay. Thus 20 years implies 40% or 50% of that pay base, not of pay plus allowances. Eligibility and unusual retirement systems need separate handling. [DoD retirement overview](https://militarypay.defense.gov/Pay/Retirement/)
- Model BRS automatic and matching TSP contributions separately, including eligibility and vesting. Receiving a contribution is different from having access to the money for current spending. [DoD BRS guide](https://militarypay.defense.gov/Portals/3/Documents/BlendedRetirementDocuments/A%20Guide%20to%20the%20Uniformed%20Services%20BRS%20December%202017.pdf?ver=2017-12-18-)
- BAH/BAS receive different tax treatment from ordinary salary. Calculate taxes on the relevant income categories; do not also add a second cash credit for the same tax advantage. [IRS Armed Forces Tax Guide](https://www.irs.gov/publications/p3)
- Continuation pay needs a branch- and year-specific eligibility window, multiplier, payment election, and obligation. Do not hardcode a universal service year from older summaries. Verify the applicable current service policy before implementation. [Statutory framework](https://usc-cdn.house.gov/view.xhtml?edition=prelim&num=0&req=granuleid%3AUSC-prelim-title37-section356), [DoD continuation pay](https://militarypay.defense.gov/Retirement/Fact-or-Fiction/continuationPay/)
- Guard/Reserve retirement requires a separate eligibility/points model; pension timing and healthcare timing must be tracked separately. [DoD Reserve retirement](https://militarypay.defense.gov/Pay/Retirement/Reserve/), [TRICARE Reserve retirement](https://www.tricare.mil/RetireReserve)
- Retiree healthcare is not a universal zero-cost benefit. Include actual household costs and Medicare eligibility/Part B requirements. [TRICARE retiree Medicare eligibility](https://www.tricare.mil/Plans/Eligibility/MedicareEligible/Retiree_and_Family)
- Model survivor coverage costs and benefits together. [DFAS SBP costs](https://www.dfas.mil/retiredmilitary/provide/sbp/cost/)
- Do not automatically add full VA disability compensation to full military retired pay. Apply the relevant offset/concurrent-receipt rules or mark the case unsupported. [DFAS concurrent receipt](https://www.dfas.mil/RetiredMilitary/disability/crdp/)
- GI Bill transfer can carry an additional service obligation; benefits already earned may remain relevant to more than one path. Value education benefits when used, avoiding a second lump-sum valuation of the same benefit. [VA transfer eligibility](https://www.va.gov/education/transfer-post-9-11-gi-bill-benefits/)

These are modeling requirements, not a complete eligibility determination. Current tables and applicable branch policies must be validated when implementing each module.

## What the existing app can provide

Repository inspection confirms these capabilities; no live account values were read for this plan:

- `Account`, `BalanceSnapshot`, and `Holding`: balances, liquidity/retirement flags, holdings, and manual investment valuations.
- `Transaction` and `Category`: spending/income history, transfers, and categorized employee contributions/employer matches.
- `Property`: property value, ownership percentage, and linked mortgage account.
- `RecurringCashFlow`, budgets, and fixed account payments: supplementary information for recurring expenses.
- `PlanningService`: starting portfolio snapshot and contribution estimates. Reuse the accounting concepts, including prevention of mortgage/property and holdings/balance duplication.
- Existing FastAPI, SQLAlchemy/Alembic, Jinja, HTMX, and Chart.js stack can support the page without introducing another frontend framework.

The existing retirement flag does not distinguish traditional, Roth, and after-tax balances. There are no dedicated military service or gross compensation models. A net deposit cannot reveal gross pay, BAH, tax withholding, TSP deductions, or employer contributions reliably. Account linking improves the starting point and expense estimates; it cannot make future promotions, returns, health costs, or job offers certain.

### Baseline review

Build a reviewable household snapshot with an as-of date and per-account freshness. Suggest spending from complete months of available history, accounting for missing history and atypical deployments/moves. Exclude transfers and credit-card payments when underlying purchases are already counted. Separate debt principal, interest, investments, reimbursements, and one-time costs.

Let users map accounts into cash, taxable, traditional, Roth, property, and debt buckets, including a split within a single account. Identify manual/missing accounts and reconcile all splits to balances. Show detected values, confirmed values, and assumptions distinctly. Reconcile modeled current take-home pay to user-confirmed pay details and deposits before trusting future projections.

Saved scenarios reference a frozen baseline and rules version; offer an explicit refresh from current accounts so an old comparison does not silently change after a sync.

## Calculation design

Use a deterministic monthly engine with annual tax reconciliation and yearly result summaries. Both paths begin on the same date and run to the same selected household horizon, initially an editable age such as 95.

For each month:

1. Apply service, career, location, household and eligibility events.
2. Calculate taxable pay, tax-exempt allowances, pension and other income streams.
3. Calculate contributions, employer deposits, benefit costs and taxes. Reconcile annual limits across jobs, including a transition year with both TSP and civilian contributions.
4. Pay living expenses, insurance, taxes and debt service; separate interest expense from principal reduction.
5. Allocate genuine surplus by a declared savings policy. Fund deficits from eligible assets in a declared order, including applicable taxes/penalties; report an unfunded deficit instead of inventing borrowing.
6. Apply returns, fees and property assumptions; retain traceable account and cash-flow ledgers.

Use decimal arithmetic for money. Project nominal amounts internally and offer a consistent today's-dollar view. Keep inflation, military pay growth, pension COLA, investment returns, and present-value discount rates distinct. Annual tax rules are estimates with stated assumptions; do not imply tax-return precision where inputs or rules are missing.

Pension cash flows belong in income. A separately displayed present value of future pension is not added to investable assets or counted again in accumulated wealth. Healthcare benefits should affect actual costs; employer premium value is informational, not another deposit. Retirement account balances must remain separate from accessible funds and from their estimated after-tax withdrawal value.

Break-even salary needs two explicitly labeled calculations: salary to match current after-tax disposable income, and starting salary to match projected wealth at a selected horizon under stated savings/raise assumptions. Explain whether the second target includes a separately valued remaining pension stream; show the underlying components. Report no crossing or multiple crossings when applicable rather than forcing a single break-even age.

## Page and outputs

Proposed navigation label: **Military Career**; route `/military-career/`.

- Baseline summary: account values, spending, as-of dates and incomplete inputs.
- Service/household profile, then side-by-side saved scenario cards.
- Primary results: take-home income, annual investable surplus, civilian salary needed to match each target, pension start/amount, and accessible versus total assets at selected ages.
- Charts: wealth over time, after-tax cash flow, and retirement income composition. Compare consistent dollars and expose the underlying annual table.
- Explanation: changes attributable to earnings, pension, taxes, matching, healthcare, household expenses, and investment growth.
- Sensitivity: conservative/base/optimistic assumptions, salary-versus-separation-date grid, promotion delays, failed retention to pension eligibility, employment gaps, market downturns, healthcare shocks and spouse earnings changes.
- Assumptions drawer: source, effective date, override, known omissions, and saved calculation version.
- Optional decision notes: deployments, time away, location control, spouse career, work satisfaction, and willingness to accept uncertainty. No invented dollar values for personal preferences.

## Implementation sequence

### 1. Foundation and baseline

Confirm personal service profile and supported paths. Add separate profile, scenario and baseline snapshot models/migrations; typed validated inputs; account tax-bucket mappings; normalized baseline service; versioned reference-data format with source/effective dates. Preserve existing Plan settings.

### 2. First useful comparison

Implement the user's applicable active-duty retirement system, stay-versus-civilian timelines, pension, basic pay/allowances, relevant bonuses and obligations, contribution/matching limits, federal and relevant-state tax estimates, healthcare, household spending, debt, and a civilian career after military retirement. Include retirement withdrawals and user-provided Social Security estimates for the lifetime view. Support explicit promotion schedules and dated compensation overrides where table automation is not yet available.

Build the new page, saving/duplicating scenarios, baseline review, annual ledger, nominal/real charts, both salary break-even targets, and deterministic sensitivity cases. Any material unimplemented benefit must appear as an omission; do not silently treat it as zero or display an unsupported path as complete.

### 3. Relevant extensions

Add Guard/Reserve if selected, advanced education/VA interactions, federal civilian pension/service-credit cases, more tax jurisdictions, equity compensation detail, and specialized deployment/overseas rules. Pull any material personal case into phase 2 instead of shipping a misleading comparison.

### 4. Uncertainty analysis

Add seeded simulations for returns, employment gaps and longevity only after deterministic reconciliation is sound. Show probabilities conditional on explicit distributions, not claimed certainty about the career decision.

Suggested structure: `app/models/military_career.py`, `app/services/military_career/` (baseline, rules, taxes, engine, comparison), `app/routers/military_career.py`, `app/templates/military_career/`, versioned reference data, and focused tests. Keep the core engine independent of the database so saved inputs reproduce outputs.

## Verification criteria

- Identical scenarios produce identical ledgers and results; opening assets and debts reconcile to the reviewed baseline.
- Pension examples verify BRS/legacy multipliers and a promotion within the high-36 window; a nonqualifying ordinary separation does not receive a longevity pension.
- TSP examples cover matching tiers, eligibility/vesting boundaries, contribution caps and a midyear civilian transition.
- Tests cover allowance tax treatment, military-to-civilian residence changes, pension versus wage taxation, and contribution deductions.
- Continuation pay is paid once on schedule and its obligation/recoupment is represented explicitly.
- Military retirement and end-of-work dates are independent; civilian earnings can coexist with retired pay.
- Debt principal, transfers, property-linked loans, employer contributions, healthcare savings and pension value are never double-counted.
- Retirement withdrawals respect account tax treatment/access rules; depleted liquidity is visible.
- Rule changes, scenario edits and refreshed balances do not mutate historical saved runs.
- Reference cases reconcile against applicable official calculators/tables and hand-computed ledgers. Exercise form validation, persistence, authentication and chart/table consistency using the repository's existing conventions.

## Personalization still needed

Collect branch/component, rank, age, service dates/credit, BRS versus legacy, and Guard/Reserve choices through input fields on the page. Then expose duty location, household status, separation/retirement dates, civilian salary/location, promotion expectations, obligations, and work after military retirement. These are runtime calculator inputs, not prerequisites the user must answer in chat before implementation.
