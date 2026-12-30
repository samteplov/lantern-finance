# What the totals mean

One definition of each monthly total, used by the dashboard, the Reports page,
Monthly Comparison, the drilldowns and the Cash Flow Sankeys. Change it here
and in `app/services/calc/` (behind `CalculationService` in `app/services/calculations.py`; the Income and Spending conditions are `calc/filters.py`) together; `tests/test_totals_consistency.py`
checks that the pages agree.

Every total leaves out transactions marked **Transfer** or **Hidden**, and
accounts that are disabled. Income and Spending also leave out accounts with
**Show Txns** off (contributions don't: they're counted on every active account).

## Income

Per category with **Include in income** on and **Include in spending** off: the
month's money in minus its money out (a paycheck correction or reversal). A
category whose money out exceeds its money in that month adds **0**, not a
negative amount: the mirror of Spending. A category with both flags on counts as
spending only (the Categories page flags it). Uncategorized money in isn't
income. Drilldowns list the corrections as negative rows and total the card's
way (`CalculationService.income_total`).

## Spending

Per category with **Include in spending** on: the month's purchases minus its
refunds. A category whose refunds exceed its purchases that month adds **0**,
not a negative amount. Plus uncategorized money out (uncategorized money in is
ignored). A drilldown lists every transaction, refunds included, but its total
is computed the same way, so it matches the card (`CalculationService.spending_total`).

## Subcategories

A subcategory (Food > Groceries) is counted exactly as above, on its own, and
then added into its top-level parent's row: on the dashboard and Reports
breakdowns, the Sankeys, Monthly Comparison and the Annual Report. The parent's
row lists its subcategories under it, and its drilldown includes their
transactions. Because each category is netted (and floored) before it is added,
a refund in one subcategory doesn't offset spending in another, and Income,
Spending and Net are the same as without the rollup
(`app/services/category_rollup.py`).

A subcategory still counts by its own flags: one with **Include in spending**
off isn't in its parent's spending row. The Categories page notes a subcategory
whose flags differ from its parent's.

A budget on a parent counts its subcategories' spending too (those with
**Include in spending** on). A subcategory with
its own budget is also counted on that row. The budget totals count each
category's spending once, and leave out the budget of a subcategory whose parent
has one, so nothing is counted twice.

The Transactions page's category filter is still exact (the parent alone), so
the Categories page counts match the lists they link to.

## Longer periods

Every longer period is the sum of its months, each counted as above. The Annual
Report's Spending, Income and category amounts add up its monthly rows, so a
refund only offsets purchases in its own month.

Monthly Comparison's **Avg** and **MoM Delta** use completed months only: the
current month is marked **MTD** and is still in progress. Avg is the average of
the completed months shown, MoM Delta compares the last completed month with
the one before, and **Total** sums every month shown, the current one included.

## Rental rows

The **RE Income** / **RE Expense** category flags only choose where an amount is
shown. On Monthly Comparison, Rental Income is the part of Income in RE Income
categories, and Rental Expense the part of Spending in RE Expense categories. A
category with RE Expense on but Spending off isn't counted on the dashboard,
Reports or Monthly Comparison (the Properties page's rental cash flow still
uses it).

The Properties top card sums each flag's transactions with their signs: a refund
in an RE Expense category reduces expenses and a reversed rent payment reduces
income (C-21). A category with both flags splits by sign. On a property's own
page, a positive assigned row whose category has RE Expense on and RE Income off
is a refund: it reduces its rental-category bucket (not floored), not income;
a negative row whose category has RE Income on and RE Expense off reduces
income, so both views split the same rows the same way.

## Contributions and Net

A contribution is a transaction in a category with Investment Flow Type
*Contribution*.

**Direction (C-4).** On **savings and investment accounts**, where the money
lands, the sign matters: a contribution or employer match is money in, and money
out in that category (a reversal) reduces it; a withdrawal is money out, and
money in reduces it. On every other account type the amount counts whatever its
sign, as it always has (so a contribution recorded as money out on an "Other"
account still counts). Each account's month is floored at 0 per flow, like
spending, so a reversal only offsets its own month: a contribution reversed in a
later month still counts in the month it was made, and the later month adds 0. The recommended setup is to categorize the savings/investment side and
mark the checking side as a transfer. Investment performance (gain = end − start
− net flows) uses the same signed amounts without the floor, because a reversal
really did take the money back out. Its flows are the ones after the starting
snapshot's date through the ending snapshot's date (C-6, C-20): a snapshot is
the end-of-day balance, so a deposit dated that day is already in it. Each account has **Contributions come out of my paycheck**:

- **On** (TSP, 401(k)): the paycheck already arrived without it, so Net doesn't
  subtract it. The Sankeys show it entering from "Payroll deductions".
- **Off** (an IRA funded from checking, brokerage, HYSA): it's paid from money
  already counted as income, so Net subtracts it and the Sankeys show it coming
  out of Income. Mark the checking side of such a deposit as a transfer, or it's
  also counted as spending.

Migration 030 turned the setting on for every account marked retirement, which
was the old rule. Accounts added later start with it off; ticking **Retirement
account** on the edit form ticks it too, so untick it for an IRA funded from
checking. Employer match never reduces Net.

**Net = Income − Spending − contributions paid from income.** On Monthly
Comparison that's Income + Rental Income − Spending − Rental Expense − the same
contributions. The Contributions rows there still show every contribution,
grouped by destination (Retirement, Non-Retirement, HYSA).

**Grouping rule:** a contribution counts as Retirement when its account is marked
retirement, whatever the account type; otherwise as HYSA/savings when the account
type is Savings, and otherwise as brokerage (Non-Retirement). Employer match is
its own group. Every page that groups contributions uses this order: Monthly
Comparison, both Cash Flow Sankeys, the Investments trend, the dashboard's
savings & investments chart and Planning (which also puts a retirement account's
balance in its retirement pot).

## Net worth

Assets minus liabilities from each active account's latest balance snapshot,
plus property equity.

- **Property equity** is your share of the value minus your share of the linked
  loan, on every page (dashboard, Properties, /plan, military calculator). A
  property with no value entered counts −loan (C-11). Linked loans are left out
  of liabilities, since equity already subtracts them.
- **Liability accounts** count what is owed. A synced card or loan with a
  positive balance (overpaid) is a credit and counts as an asset
  (`calculations.owed_and_credit`), shown as cash in the asset pies and listed
  with the assets (`counts_as_asset`); a manual one counts `abs(balance)` as
  owed, since manual balances were entered with either sign.
- **Manual investment accounts** are worth their holdings
  (`app/services/holdings_value.py`): price × shares, or cost basis for a holding
  with no price (a $0 basis is unknown). If a holding has neither, the account uses its latest snapshot,
  and the daily snapshot keeps it (C-8).
- Today's history row is rewritten after every sync (scheduled or Sync Now) and
  price refresh, and by the daily snapshot job, so the last of them to run
  leaves it current.

## Investment performance

The Investments page's per-account performance for a window (1 month, 3 months,
YTD, 1 year...):

- **Start and end balances** are the account's snapshots at the window's ends
  (an account that first appears inside the window starts at its first snapshot).
- **Net contributions** are contributions plus employer match, minus withdrawals,
  dated after the start snapshot's date and through the end snapshot's date
  (`InvestmentAnalyticsService._flow_window`, C-6/C-20). A snapshot is the
  balance at the end of its day, so a deposit on the start day is already in the
  start balance and isn't counted again. These sums use `flow_amount_expr()`
  without the per-month floor, so a reversal reduces them (C-4).
- **Gain** = end − start − net contributions: what the market did.
- **Return %** = gain ÷ (start + half of net contributions), the simple
  Modified Dietz approximation that treats money added during the window as
  invested for half of it. No return is shown when that base is zero or less.

These are estimates for one window, not time-weighted or money-weighted returns
over an account's life (ROADMAP FEAT-10).
