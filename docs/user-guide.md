# User guide

What each page does and how to set the app up after the first login. How the
totals are defined is in [metrics.md](metrics.md).

## The pages

| Page | What it shows |
|---|---|
| **Dashboard** | Net worth, assets, liabilities and real-estate equity; market indices and your balance changes; liquidity, retirement savings and asset allocation; the 30-day cash forecast. |
| **Transactions** | Every synced or manual transaction, with search, filters, quick filters, bulk edits, notes and CSV export. **Rule…** on a row starts a categorization rule from it. |
| **Accounts** | Balances by account, with settings per account: liquid, retirement, paycheck contributions, payment due day. Unused accounts can be disabled, or deleted after a review page lists what goes ([account deletion](account-deletion.md)). |
| **Categories** | Categories, subcategories, what each counts toward (income, spending, an investment flow, rental income or expense) and the rules that categorize new transactions. |
| **Properties** | Rental properties: value history, loan and equity, rental income and expenses by IRS-style category, PDF receipts ([rental reporting](rental-reporting.md)). |
| **Investments** | Holdings across accounts, priced from Yahoo Finance and the TSP site; portfolio value, performance over time, contributions and employer match. |
| **Budgets** | Monthly budgets per category against actual spending. |
| **Payments** | Upcoming credit card and loan due dates by month, with estimated amounts and quick payment links. |
| **Plan** | A long-range net-worth projection from your balances, savings rate, returns and debt payments. |
| **Military Career** | Compares staying in, leaving and a Guard/Reserve path from your balances, with editable assumptions ([scope and limits](military-career-v1.md)). |
| **Forecast** | A day-by-day projection of liquid cash from recurring income and expenses, 30 to 180 days out. |
| **Reports** | Monthly summary, spending by category, a cash-flow Sankey, Monthly Comparison across months and the Annual Report. Every total opens a list of the transactions behind it. |
| **Settings** | SimpleFIN connection, time zone, background job status, **Run Scheduled Jobs Now**, **Export Everything** and the running version. |

Bank data comes from [SimpleFIN Bridge](https://beta-bridge.simplefin.org/), a
paid service that connects to most US banks and hands out a read-only access
token. Without it, add manual accounts and transactions, or holdings to manual
investment accounts.

The **Military Career** page starts from your account balances and lets you compare staying, leaving, and a manually estimated Guard/Reserve path. Active-duty basic pay comes from the 2026 DFAS table and your grade/service credit. Add a separate promotion timeline to each path to compare faster or slower promotion, then save the comparison. See [calculator scope and limitations](military-career-v1.md); future pay-table raises, taxes and some benefits use explicit estimates.

Use the **Dark mode** / **Light mode** button in the sidebar or on the login page
to switch themes. The choice is saved in the browser; with no choice saved, Lantern
opens in its dark theme. Charts use the same colours in both themes: green for
income and assets, red for spending and debts, blue for balances.

## First-time setup

After logging in:

1. Go to **Settings**.
2. Connect SimpleFIN (if you want automatic account/transaction sync).
3. Go to **Categories** and configure category rules. The rule form shows how many
   transactions a pattern matches as you type, and **Rule…** on a transaction row
   starts a rule from that transaction.
4. For contribution analytics, set category **Investment Flow Type** to:
   - `contribution`
   - `employer_match`
   - `withdrawal`
   A category with an Investment Flow Type counts in Saved & invested only, so its
   **Include in income** and **Include in spending** boxes must be off; the form
   enforces this, and the Categories page marks categories that break it with
   **⚠ Check flags**. A category counts as income *or* spending, not both.
   Each category needs its own name: dropdowns list categories by name, so a
   new or renamed category can't reuse another's.
   For money moved between your own accounts (for example a HYSA), categorize the
   savings-account side as a contribution or withdrawal and mark the checking side
   as a transfer. A category rule into a contribution/withdrawal category keeps
   sync from flagging new matching rows on savings and investment accounts as
   transfers; the checking side is still flagged.
   Transactions marked as transfers are left out of every total. To check what
   sync marked, use the **Type: Transfers only** filter on the Transactions page;
   the Settings page shows how many the last sync marked.
5. For HYSA breakdown in charts, make sure HYSA accounts use account type **Savings**.
   On each retirement or investment account, set **Contributions come out of my
   paycheck**: on for TSP/401(k), off for an IRA or brokerage account you fund from
   checking. Monthly Net subtracts only contributions with it off. See
   [metrics.md](metrics.md) for how every total is defined.
   On **Accounts**, turning **Show Txns** off for an account hides its transactions
   from the Transactions page and leaves them out of income and spending totals
   (dashboard, Reports, Budgets). Its balance still counts toward net worth, and
   savings/investment contributions still count.
6. On **Settings**, choose your **Time Zone** so evening transactions, the daily
   snapshot and month-to-date totals use your local date (unset means UTC).
7. On **Plan**, enter your **Mortgage Payment** (principal and interest for every
   property-linked loan, as one total) and **Mortgage Interest %** separately from
   **Other Debt Payment** (student, car loans). Returns compound to the yearly rate
   you enter.
8. Open **Forecast** to add recurring income and expenses. Positive amounts are
   income and negative amounts are expenses; the dashboard shows the same 30-day
   projection. You can enter an event manually or select a recent real transaction
   as a starting point, with a one-time or repeating schedule. On the Forecast page,
   choose one checking account as the starting balance or use all liquid accounts.
   The dashboard widget has its own persistent account selector and uses the same
   forecast calculation. Pick a 30, 60, 90 or 180-day horizon; **Edit** changes an
   event in place. Forecast events are estimates and never create transactions.
   A synced account's balance counts as of its last sync: events due since then are
   added today, and events due by then are treated as already in the balance.
