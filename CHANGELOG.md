# Changelog

All notable changes to this project are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

## [v0.3.1] - 2026-12-31

Security and robustness fixes from GitHub's code scanning and an independent
review of the whole codebase, plus upgraded Python dependencies.

### Upgrading from v0.3.0

No migrations, no new settings and no report totals move.

- **First release from the public repository.** If the server's checkout
  still points at the old `finance-tracker` repository, switch it once before
  deploying (same folder, don't re-clone); see
  [Moving a server to the public repository](docs/operations.md#moving-a-server-to-the-public-repository).
  Then `scripts/deploy.sh` deploys v0.3.1 as usual.
- **Compose change:** the deploy's `docker compose up -d` recreates
  `docker-socket-proxy`, `uptime-kuma` and `dozzle` on a new internal network.
  Nothing to do by hand.
- **Optional, once:** `chmod -R go-rwx backups` on the server makes older
  pre-deploy dumps and volume backups private (the volume tars are owned by
  root, so use `sudo`). New backups are private already.
- Any form post over 1 MB is now refused. Nothing in the app sends one;
  receipt and CSV uploads keep their own limits.
- A category colour saved in a format other than `#rrggbb` now shows as grey
  until you pick a colour for it again (colours chosen with the colour picker
  are already in that format).
- The image is rebuilt with the upgraded dependencies. numpy stays on 1.26:
  numpy 2 won't start on older CPUs without x86-64-v2 support.

### Added

- **Dependabot** proposes dependency updates every Monday (grouped per
  ecosystem) and, with security updates turned on in the repository settings,
  security fixes as soon as an advisory is published. A few upgrades are held
  back on purpose, for security fixes too; see `docs/development.md`.
- **Secret scanning on every push to `main` and every pull request** with gitleaks, using
  `.gitleaks.toml` (the built-in rules plus SimpleFIN access URLs and
  `SECRET_KEY`/`ENCRYPTION_KEY`/`AUTH_PASSWORD` values), and a weekly scan of
  the whole history. No change to the app itself.

### Changed

- **Python dependencies upgraded** to their current releases (numpy stays on
  1.26), including FastAPI 0.170, Starlette 1.11, SQLAlchemy 2.1, Celery 5.7,
  cryptography 51 and the `redis` client 8. `tzdata` is now a direct
  dependency, so time zones work even where the OS has no zone database. No
  database migration and no configuration change; the next deploy rebuilds
  the image as usual.

### Security

Found by GitHub's code scanning (CodeQL) on the public repository.

- **Error messages can no longer run script.** The error toast read a failed
  request's message as HTML on a scratch element, where an `<img onerror>`
  still runs; it now reads it in an inert document. (A regex rule's error
  message, for one, quotes part of the pattern you typed.) The
  duplicate-category message is now sent as plain text.
- **The login page's `next=` link stays on the site** even with a tab,
  newline or backslash in it (browsers drop or rewrite those, so
  `/<tab>/example.com` could have meant another site).
- **Listing refresh picks Zillow or Redfin by the URL's host**, not by the
  site's name appearing anywhere in it. Fetches were already limited to those
  two sites.

From an independent review of the whole codebase:

- **Bank data can no longer poison the database or stop the sync.** A
  SimpleFIN amount or balance of `NaN`, `Infinity`, text or an out-of-range
  number was stored as is (a NaN breaks every page that adds amounts up), and
  one malformed transaction (missing id, date or amount) failed the whole sync,
  every account included, until it aged out of the 90-day window. Each account
  and transaction is now checked on its own; a bad one is skipped and listed
  with the sync's warnings. Over-long names and descriptions are cut to fit
  instead of failing that account on every sync (descriptions keep their
  spacing, so rules and search match as before), and amounts are rounded to
  cents the way the database already rounded them. A bad optional value
  (available balance, balance date) is ignored instead of skipping the account,
  and a pending transaction with no posted date yet is left for a later sync
  instead of being stored as 1 January 1970.
- **Large uploads to the public login form are refused.** Any form post over
  1 MB is now refused before it's read; before, a file sent to `/login` was
  written to a temporary file of any size without signing in. Receipts and
  CSV imports keep their own limits.
- **The Docker API proxy is reachable only from Uptime Kuma and Dozzle.** It
  was on the shared network, and its read-only API shows every container's
  settings, the app's secrets included. **Deploy:** the next
  `docker compose up -d` (part of every deploy) moves the three containers to
  the new network; nothing else to do. Create Uptime Kuma's admin account right
  after a first start: until then anyone on the network can claim it.
- **Backups are readable by their owner only.** Database dumps (daily, weekly
  and pre-deploy) and volume backups (including Caddy's CA key) were readable
  by every local user. New ones are written with `umask 077`, and the daily
  backup also tightens existing dumps. **Optional, once on the server:**
  `chmod -R go-rwx backups` covers older pre-deploy dumps and volume backups.
- **Every response refuses framing** (`X-Frame-Options: DENY`,
  `frame-ancestors 'none'`) and content sniffing, and sends the referrer only
  to this site.
- **Login no longer reveals the username by its response time**: the password
  is checked even when the username is wrong.
- **Category colours must be `#rrggbb`.** A colour is placed in the page's
  styles, so a value such as `red;background:url(...)` added CSS that loaded an
  outside address. A stored colour in another format shows as grey; saving a
  category with its colour unchanged still works.

### Fixed

- Errors instead of crashes (500s on Postgres) for:
  - text longer than its column: account name and institution, category name,
    rule pattern (the "Create rule" page allowed 500 characters for a
    255-character column), property name, address, city, state and ZIP code,
    and a manual transaction's description;
  - an invalid account type or asset class;
  - a rule priority beyond ±1,000,000;
  - a manual transaction dated before 1900 or after 2100, and a card's
    estimated-payment drilldown for a due date outside 1900-2100;
  - a Transactions page number over 1,000,000;
  - a history CSV that the CSV reader can't parse (a field over its size
    limit).
- Merging an account with a very long name no longer fails when " (Merged)" is
  added to it.
- **Transactions search** treats `%` and `_` as ordinary characters: "50%"
  found "500" too. The duplicate check for a new manual transaction does the
  same.

## [v0.3.0] - 2026-12-29

### Upgrading from v0.2.1

No migrations, settings or configuration changes, and no report totals move.
The Docker image, boot unit and backup files keep their `finance-tracker`
names, so `scripts/deploy.sh` works as before. Browsers that never chose a
theme now open in dark mode; a saved Light mode choice is kept.

Later releases come from the public repository, `samteplov/lantern-finance`.
After deploying v0.3.0, point the server's checkout at it once, in the same
folder (don't re-clone: Compose names the database volume after the folder).
See [Moving a server to the public repository](docs/operations.md#moving-a-server-to-the-public-repository).

### Changed

- **The app is now called Lantern**, with a new logo: a tin lantern whose
  window holds three rising bars. It appears in page titles, the sidebar, the
  login page, the browser tab, the iPhone home-screen icon, the README and the
  docs. Data exports are named `lantern-export-<date>.zip`.
- **New "Harbor" colours:** deep navy with a lantern-amber accent, in a dark
  theme (now the default for new visitors) and a matching light theme.
- **Charts share one palette** in both themes: green for income and assets,
  red for spending and debts, blue for balances, amber for highlights. Pie
  slices are separated by the card colour instead of white lines.
- New installs get default categories in the same palette. Existing
  categories keep the colours you gave them.
- The README release badge reads the repository's tags, now that the
  repository is public.

Releases before v0.3.0 were made in a private repository; their tags aren't
in this one.

## v0.2.1 - 2026-12-29

### Upgrading from v0.2.0

No migrations, settings or configuration changes, and no report totals move.
Deploy with `scripts/deploy.sh` (it picks up the newest tag; see
[Deploying an update](docs/operations.md#deploying-an-update)). After it:

- Check any manual credit card or loan account: one created while "This is an
  asset" was unticked was saved as an asset (fixed below). If it shows as an
  asset, untick the box in its Edit dialog.

### Fixed

- **Categories → Manage rules opened only the rule preview.** The live preview
  under the rule form took the dialog's swap target, so its first load replaced
  the whole dialog (the rules table and the form) with the preview, which then
  had no pattern to read. The preview also never updated while typing, on the
  dialog or on the "Rule…" page from a transaction: its `changed` trigger
  compared the form's value, which a form doesn't have. Both fixed;
  `tests/test_htmx_inheritance.py` checks every template for these mistakes,
  and for an inherited `hx-swap` or `hx-disabled-elt`.
- **Chart pages threw errors, and some charts stayed blank.** The theme
  handler wrote Chart.js's resolved options back into each chart, which broke
  the next update on every chart page. The dashboard's Liquidity doughnut never
  drew; other charts went blank or half-drawn after a resize, and the theme
  colours stopped after the first chart.
- **Add Manual Account saved a liability as an asset** when "This is an asset"
  was unticked, so a manual credit card or loan added to net worth. Accounts
  saved this way keep their setting; untick it in the account's Edit dialog
  to fix one.
- **Holdings → Add Holding never showed the ticker check's answer.**
- **Form errors were lost behind "Request failed (400)."** Add Manual
  Transaction now shows its error in the dialog with what you typed. Forecast's
  add form keeps what you typed and says what was wrong, and a refused "from
  transaction" now shows a message (it used to reload with none). Plan keeps
  your edits when a value is refused, and the message names the field.
- **Error messages were hidden behind open dialogs.** The error toast now
  appears inside the open dialog, at the top. Dialog forms with their own error
  box no longer show the message twice.
- **Dialogs showed the previous item while the next one loaded.** For example,
  Delete on one category could briefly show another's form. The category, rules,
  account edit and manual transaction dialogs now open with a spinner.
- **Double clicks could send a request twice:** adding, editing and deleting
  rules, deleting a category, saving the time zone, Run Scheduled Jobs Now,
  Import History, and Refresh from Zillow/Redfin.
- **The rule preview sent two requests** when a checkbox or match type changed.
- **Editing an account's type, active state or asset setting** left its row
  in the old group on the Accounts page; the page now reloads.
- **Names:** a name of only spaces is refused for accounts, and new or renamed
  categories can't reuse another category's name, which made the two
  indistinguishable in dropdowns. Existing duplicates still save.
- **Signing in from a bookmark kept the page but dropped its query string**
  (for example a budget month); it now keeps both.
- **Smaller fixes:**
  - Transactions → Apply to Selected says what it changed, and refuses when
    everything is set to "keep" (it used to reload silently).
  - Re-apply Rules reports how many transactions changed category; it used to
    say "No transactions matched any rules" when nothing changed.
  - Account merge offers only accounts of the same type, and opening the
    review without one shows a message, not JSON.
  - Military Career: "Save as copy" names the copy "… (copy)", and "Review
    latest balances" shows readable labels.
  - The navbar theme button stays an icon.
  - Phone-width layout fixes: Dashboard's Take Snapshot, Forecast's Apply,
    and the rules dialog's buttons.
  - The Payments month label is readable in dark mode.
  - A tab icon (SVG, with PNG and `/favicon.ico` fallbacks) and an iOS home-screen
    icon; `/favicon.ico` used to be a 404 on every page.
  - Going Back on a property page no longer blanks its value chart.
  - The Annual Report hint no longer mentions hovering.
  - README screenshots retaken: the dashboard's showed the blank Liquidity chart.

## v0.2.0 - 2026-12-28

### Upgrading from v0.1

No new required settings, and every migration since v0.1 (022-033) is additive.
The server's own `scripts/deploy.sh` predates tag deploys (it deploys the tip of
`main`, and a copy from before ENG-12 doesn't name images by version), so run
v0.2.0's script for this one deploy:

```bash
cd ~/finance-tracker
git fetch --tags origin
git show v0.2.0:scripts/deploy.sh > scripts/deploy-v0.2.0.sh   # must sit in scripts/
bash scripts/deploy-v0.2.0.sh v0.2.0
rm scripts/deploy-v0.2.0.sh
docker compose exec -T app printenv APP_BUILD                  # v0.2.0
```

Don't `git pull` first: the script stops a container that still runs code from
`./app` (before ENG-12) before it changes the checkout. After this,
`scripts/deploy.sh` deploys the newest release tag (or `scripts/deploy.sh vX.Y.Z`
for one), leaving the checkout detached at it; `--branch main` deploys the tip of
`main` after a `git checkout main`. Then choose your time zone in Settings →
**Time Zone**, and enter **Mortgage Payment** on the Plan page (see below).

### Added

- **Deploys are by release tag.** `scripts/deploy.sh` fetches tags and checks
  out the newest `vX.Y.Z` detached, or the tag you name. It refuses a tag older
  than what's checked out, because going back is a rollback that needs a
  database downgrade first. Pre-releases (`v0.3.0-rc1`) are deployed only by
  name. `--branch <name>`, or `DEPLOY_BRANCH`, deploys a branch's tip as before
  (from that branch, not a detached release), and now also fetches tags, so the
  image is named after a release tag on that commit.
- **Documentation rewrite.** A short README with screenshots, and a `docs/`
  set: [user guide](docs/user-guide.md), [configuration](docs/configuration.md)
  (every environment variable), [operations](docs/operations.md) (the deploy,
  backup, monitoring and troubleshooting runbooks moved out of the README,
  unchanged), [architecture](docs/architecture.md) with diagrams,
  [database](docs/database.md) with a generated entity-relationship diagram,
  [development](docs/development.md) and [CONTRIBUTING.md](CONTRIBUTING.md).
  `docs/metrics.md` now also defines investment performance (gain and Modified
  Dietz return).
- **Deploy guides** for a local machine, a home server, a cloud VPS (AWS
  Lightsail/EC2, DigitalOcean, Hetzner, Azure VM), Fly.io, Render, Railway,
  Azure Container Apps and Supabase, plus
  [Putting it on the internet](docs/deploy/internet-exposure.md). The platform
  guides follow each provider's documentation and are marked as not yet tested
  end to end.
- **`CADDY_TLS`.** Set it to an email address to have Caddy fetch a
  browser-trusted Let's Encrypt certificate for a public `APP_HOST`, for a VPS.
  Unset, it stays `internal` (Caddy's private CA), as before. The next
  `docker compose up` recreates the Caddy container once (its environment
  changed); the CA in `caddy_data` is kept, so devices stay trusted.
- **The example `ENCRYPTION_KEY` (`replace-with-a-fernet-key`) refuses to boot**,
  like the example `SECRET_KEY` and password. It used to boot and fail only when
  SimpleFIN was saved. Real keys are unaffected.
- **Migrations accept a URL-encoded database password** (`%40` for `@`).
  Alembic's config parser read the `%` as interpolation and crashed.
- **`PUBLIC_HOSTS`**, for hosting platforms whose proxy doesn't pass the
  browser's `Host` header on, which made every form fail with "cross-origin
  request blocked". Unset, the check is unchanged.
- **Platform database URLs work as given.** `postgres://` and `postgresql://`
  URLs are rewritten to `postgresql+asyncpg://`, and `?sslmode=` becomes
  asyncpg's `?ssl=`. Existing `postgresql+asyncpg://` URLs are untouched.
- **The web container listens on `$PORT`** (default 8000, as before) and trusts
  proxy headers on its own, so a platform can run the image without a command
  override. Compose still passes its own command.
- **Demo data:** `scripts/seed_demo.py` fills an empty database with a year of
  made-up accounts, transactions, holdings, a rental and budgets (the source of
  the screenshots). It refuses to run on a database with accounts.
- **MIT license.** `pyproject.toml` now lists the real dependencies (kept equal to
  `requirements.in` by a test), the license, and `requires-python = ">=3.12,<3.13"`.

- **Time zone setting (C-9).** Settings → **Time Zone**. The server runs in UTC,
  so every evening in the US was dated a day ahead: transactions posted after
  about 7 pm Eastern, the daily net-worth snapshot (often written between
  00:00 and 03:59 UTC), and "this month" from the last evening of
  a month. With a zone chosen, "today", month-to-date totals and bank timestamps
  use local time; a bank timestamp of exactly midnight UTC (a date-only posting)
  keeps its date. Not set means UTC, as before, so nothing moves on deploy.
  **After deploying, pick your zone on the Settings page.** Dates already stored
  are not changed.

- **Plan: Mortgage payment and Mortgage interest % (C-7).** The plan now pays your
  property-linked loans down with their own payment (one total for every
  property) and rate, and property equity is the projected value minus what's
  left on the mortgage. Before, equity grew at the appreciation rate and the
  mortgage was never paid down, so long projections understated equity (about
  $148k low at 10 years on a $400k home with a $300k mortgage). The old **Debt
  Payment** is now **Other Debt Payment (student, car)** and pays only debts not
  linked to a property, as it always did. Migration 031 adds the two fields with
  a payment of $0 (balances held flat, as before) and 6% interest, so **enter your
  mortgage payment and rate on /plan after deploying**. **Real Estate Equity**
  contribution is now **Extra Mortgage Principal**: it pays the mortgage down, and
  adds to equity once it's paid off. Enter the full payment: a part-owned
  property's whole loan is amortized and equity takes your share. A property with
  no value entered counts its loan as negative equity, as on the dashboard (C-11).
  The page warns when the payment is less than the interest.
  Once the mortgages are paid off the payment stops (it isn't redirected to
  savings). Extra principal on a part-owned property adds your share of it to
  equity until the loan is paid off.

- **"Contributions come out of my paycheck" account setting.** On an account's
  edit form. On for TSP or a 401(k): monthly Net doesn't subtract those
  contributions, because the paycheck already arrived without them. Off for an
  IRA, brokerage account or HYSA you fund from checking: Net subtracts those
  deposits, and the Cash Flow Sankeys show them coming out of Income. Accounts
  with it on get a **Paycheck** badge. Migration 030 turns it on for every account
  currently marked retirement, so no total changes on deploy; **untick it on an
  IRA you fund from checking** to have Net count those deposits (this lowers Net
  in the months they happened, past months included). Accounts added after the
  deploy start with it off; ticking **Retirement account** on the edit form ticks
  it too (untick it for an IRA). See `docs/metrics.md`.

- **Review the transactions sync marked as transfers.** Transfers are left out of
  every total, so a wrong guess hides real spending.
  - The Transactions page has a **Type** filter: All types, Transfers only, or Not
    transfers (`?transfer=only` / `?transfer=exclude`).
  - After a manual sync, the result says how many new transactions were marked as
    transfers, with a **Review transfers** link. This includes a sync where some
    accounts failed: the accounts that synced were still imported.
  - Every sync that imported data, including the scheduled ones, records that
    count, and the Settings page shows it with the same link. It covers the most
    recent sync only; use the Type filter with a date range for earlier ones. The
    link lists all transfers, newest first, on accounts with **Show Txns** on;
    filter by an account to see one with Show Txns off.

- **Deploy script, `scripts/deploy.sh`.** Runs the production deploy sequence one
  step at a time, prints each command and whether it passed, and stops at the
  first failure with what state the server is in and what to do next. It checks
  the branch, uncommitted changes, fast-forward, the db container, the Dozzle
  secret and free disk space before stopping anything; verifies the database
  dump before building; and checks the services and migration revision at the
  end. `--dry-run` lists the steps, `--yes` skips the question. See README
  "Update on Production Server", which also gains a Rollback section.

- **Delete unused accounts.** A disabled account's detail page now has a **Delete
  Account** section. It opens a review page that shows exactly what will be deleted
  (transactions with date range, hand-set categories, hidden transactions, balance
  snapshots, holdings, recurring forecast items) and what changes afterward. Current
  totals and saved net-worth history don't change, because disabled accounts are
  already excluded; the CSV transaction export loses the rows. Deletion is refused
  unless the account is disabled, SimpleFIN-linked accounts are in manual mode, it
  isn't a property's loan account, and none of its transactions are linked to rental
  properties. You also have to type the account name. The checks run again on the
  server inside the delete transaction, and any failure rolls everything back.
  SimpleFIN-linked accounts leave a tombstone so sync doesn't recreate them. See
  `docs/account-deletion.md`.
- The CSV transaction export accepts an optional `account_id` query parameter.
  Existing export URLs are unchanged.
- **Continuous integration.** GitHub Actions now runs, on every pull request:
  - the Python tests on Python 3.12, including the real-Postgres tests
  - ruff
  - a migration upgrade/downgrade round trip
  - the JS tests
  - a vendored-asset freshness check
  - a report-only `pip-audit`
- **Page smoke test.** It loads every page and partial against a seeded database,
  signed in through the real middleware, on SQLite and on Postgres.
- **Totals characterization tests.** They pin today's dashboard, report, annual and
  investment totals in `tests/golden/totals.json`, so any change to a total shows up
  as a reviewed diff. Some of the pinned numbers are known to be wrong on purpose:
  the C-12 and C-13 cases.

- **Transactions: sort, search as you type, inline editing (UI-16).** Click a
  column header (Date, Description, Account, Category, Amount) to sort; click
  again to reverse. It works from the keyboard and keeps your filters. The search
  box filters as you type. **Edit** now also changes the description (on a synced
  transaction the bank's original stays and rules still match it; clear the box
  to go back to it) and adds a **note**. On transactions you entered by hand you can change the date and
  amount too; synced ones keep the bank's. Report, annual and investment-flow
  drilldowns have an **Edit** link that opens just that transaction
  (`/transactions?txn=<id>`). Migration 033 adds the note column.

- **Rules from a transaction, with a preview (UI-41).** **Rule…** on a
  transaction row opens a form with a pattern suggested from its description. It
  and the Match Rules form show, as you type, how many transactions the pattern
  matches, how many of them you categorized by hand (a rule leaves those alone),
  and a few examples.

- **Forecast you can act on (UI-43).** Pick a 30, 60, 90 or 180-day horizon; the
  chart shows a $0 line, marks the lowest balance, and puts a marker on each day
  with scheduled events (hover for which). Scheduled events have an **Edit** page,
  so changing an amount or date no longer means deleting and re-adding.

- **Merge review page (UI-13).** Merging an account now goes through a page that
  lists what will move (transactions, daily balances, holdings, property loan
  links, forecast events, settings), which daily balances are dropped because the
  target already has one for that day, and what happens to the sync feed. Nothing
  changes until you confirm there. Cases the merge refuses are shown on that page.

- **Delete a category and move its transactions (UI-18).** Delete opens a dialog
  listing the transactions, rules, budgets and subcategories involved, and lets
  you move the transactions to another category instead of leaving them
  uncategorized. Moved transactions keep that category when rules run again.

- **System status and `/health/jobs` (ENG-5).** Settings → **System status**
  shows when each background job (the scheduler, bank sync, price refresh, the
  net-worth snapshot) last succeeded and last failed, with the error. The public
  `/health/jobs` returns 503 when one is overdue, for an Uptime Kuma monitor
  (README → Monitoring); it shows ages only. A sync in which every account
  failed, and a price refresh that priced none of your holdings, count as
  failures. Bank sync isn't counted until
  SimpleFIN is connected. It reports 503 until the first daily run after deploy.

- **Weekly backup restore check (ENG-6).** `scripts/verify_backup.sh` restores
  the newest database dump into a throwaway Postgres and checks it, warning when
  the dump grows sharply. **After deploying, re-run
  `./scripts/install_db_backup_cron.sh`** to schedule it weekly.

- **Export everything (ENG-7).** Settings → **Export Everything (ZIP)**: every
  table as JSON and CSV, the receipt PDFs, and a manifest with the app version
  and migration revision. The stored SimpleFIN credential is left out.

- **Timing logs (ENG-10).** One `app.timing` log line per request and per call
  to Yahoo, TSP, SimpleFIN or Zillow/Redfin, with slow ones as warnings.

- **Stale price badge (ENG-11).** A holding whose price hasn't refreshed in 48
  hours shows "stale" next to the price on the holdings and Investments pages.

### Changed

- **`.env.example` now shows `SYNC_INTERVAL_HOURS=24`**, the code's default (one
  bank sync a day, with the daily jobs), instead of 6. It only affects new
  installs copying the example. An existing `.env` keeps its value.

- **Deploys use one versioned image, and the site stays up while it builds
  (ENG-12).** The code is baked into `finance-tracker:<version>` (from `git
  describe`), shared by `migrate`, `app` and `worker`; `finance-tracker:current`
  is the deployed one and is what Compose and the boot unit start. Production no
  longer bind-mounts `./app`/`./tasks` or runs `--reload`, so `git pull` doesn't
  change the running code, and the site is down only while the database migrates
  and the containers restart (it was down for the whole build). `scripts/deploy.sh`
  checks the app is running the new build, keeps the newest 3 versions for
  rollback (`DEPLOY_KEEP_IMAGES`) and removes older ones and the three
  per-service images from before. Rollback is now "re-tag the previous version as
  current and start it" (README → Rollback). Settings → About shows the build.
  Live reload for development moved to `docker-compose.dev.yml`
  (`docker compose -f docker-compose.yml -f docker-compose.dev.yml up -d --build`).
  **Deploy this change by running `scripts/deploy.sh` as usual, without pulling
  first.** The copy on the server is the old script: it stops the app and
  worker before pulling (they still run the code from the folder), builds
  `finance-tracker:current` and starts it. From the next deploy on, the new
  script builds while the site stays up. (Pulling first would put the new code
  live in the old containers until the new script stops them.) The three old
  per-service images are kept for a rollback; README → Rollback says how to go
  back to them and when to remove them. No new setting is required.

- **The daily jobs run at a fixed local time (ENG-4).** Bank sync, then price
  refresh, then the net-worth snapshot now run once a day at or after 04:00 in
  the time zone set in Settings (`DAILY_JOBS_HOUR`, default 4), in that order.
  Before, each ran every 24 hours counted from whenever the worker last
  started, so a deploy at 3 pm moved them to 3 pm and they could run out of
  order. A server that was off at 4 am runs them when it comes back, and
  restarting the worker no longer reruns or delays them. `SYNC_INTERVAL_HOURS`
  under 24 still adds an interval sync (so with `SYNC_INTERVAL_HOURS=6` there
  is one extra bank pull a day, at 04:00). Takes effect when the worker restarts
  (the deploy does this); no new setting is required. About 15 minutes after
  the deploy, the first check runs the day's jobs once if it's past 04:00. With
  no time zone chosen in Settings, 04:00 means 04:00 UTC. Run Scheduled Jobs Now
  counts as the day's run, and won't start while a run is going.

- **Zillow estimates are found when the page cache escapes its quotes (ENG-11).**
  The Zestimate search now also matches `\"zestimate\":123`, as well as the plain form.

- **Subcategories roll up into their parent (C-18).** A subcategory (Food >
  Groceries) now adds into its parent's row on the dashboard and Reports
  breakdowns, the Sankeys, Monthly Comparison and the Annual Report, and is
  listed under it. A parent's drilldown includes its subcategories'
  transactions. A budget on a parent counts its subcategories' spending
  (those with Include in spending on), so **a parent's budget actual, and the
  budget totals, go up** by that spending; the totals count each category once.
  **Income, Spending and Net don't change:** each category is still netted on
  its own first. Only the per-category rows move, and only if you use
  subcategories (production has none). Subcategories keep their own flags; the
  Categories page notes one whose flags differ from its parent's. See
  `docs/metrics.md`.

- **Faster pages (PERF-5, PERF-7, PERF-1 follow-up).** Chart.js (about 260 KB)
  now loads only on the nine pages that draw charts. Bulk categorize is one
  database update instead of one query per transaction. The Annual Report
  drilldown filters in the database instead of loading the whole year. The
  Properties page loads only the selected year's rental rows and adds up
  lifetime return in the database. The dashboard reads each account's latest
  balance once instead of three times.

- **Accounts page grouped by type (UI-44).** Active accounts are listed under
  their type (Checking, Savings, Credit Card, …) with a subtotal of the balances
  shown. Inactive accounts are in a collapsed section at the bottom. A sync error
  badge offers **Fix** (Settings) and **Switch to manual**.

- **Rental transactions update in place (UI-42).** On a property page, assigning,
  re-categorizing, unassigning and receipt uploads or deletes refresh just the
  rental section, without a full page reload. Unassigning or deleting a receipt
  now keeps you on that transaction's month instead of jumping back to this one.

- **One money format everywhere (UI-12).** Negative amounts read `-$1,234.56`
  instead of `$-1,234.56`, and changes show `+$12.50`/`-$12.50`, on every page
  (a `money` template filter replaces ~160 hand-written formats). A zero change
  shows `$0.00` rather than `+$0.00`. Forecast amounts now show their sign
  (a negative transaction in the "use a real transaction" list read like a positive one).
- **Month navigation (UI-40).** Dashboard, Reports, Budgets and the rental pages
  share one control: previous / month picker / next, plus **This month**. The
  dashboard's month summary, budget snapshot, top categories and savings flow can
  now show an earlier month (`/?period=YYYY-MM`). Budgets can step into future
  months; the others stop at this month. Rental pages take `?period=` too, and the
  old `?year=&month=` links still work. Changing the dashboard's forecast account keeps the month
  and chart periods you were looking at.
- **Phones (UI-15).** The Accounts and Transactions tables show the essentials on
  narrow screens (type, status and sync errors, or account and category, under the
  name), and Payments lists the month's due dates instead of a cramped calendar.
- **Accessibility (UI-17).** Every form field has a name screen readers announce,
  row checkboxes and toggles say which row they belong to, and sync times in the
  Accounts tooltips are in your time zone.

- **Removed unused pages (UI-28).** `/reports/monthly` now redirects to Reports
  for the same month; `/partials/balances` and `/partials/recent-transactions`
  (not linked from anywhere) are gone, with their templates.

- **Investment performance counts only deposits not already in the starting
  balance (C-6, C-20; approved, moves totals).** A balance snapshot is the
  end-of-day balance, so deposits dated on or before the starting snapshot are
  already in it. Each account's gain now counts flows after its starting snapshot
  through its ending one. Before, an account opened partway through the period
  showed its opening deposit as a loss (a $10,000 deposit, unchanged balance:
  "−$10,000"), a deposit on the first day was subtracted twice, and a deposit
  after an older ending balance was subtracted before it showed up. The
  contributions drilldown lists the same window and shows its dates. In the test
  data, TSP's 3-month row moves from −$670 to −$750 gain: an $80 net withdrawal
  dated before its first snapshot no longer counts.

- **Net worth (C-11; approved, moves totals).**
  - **One property-equity rule.** A property with a linked loan but no value
    entered counts −loan everywhere, as the dashboard already did. Properties'
    Total Equity showed $0 for it (its card now shows −loan, "No value entered"),
    and /plan and the military calculator left the loan out.
  - **An overpaid card is a credit, not debt.** A synced card or loan with a
    positive balance (money the bank owes you) counts as an asset on the
    dashboard (including both asset pies and the Reports asset table, as cash),
    in net-worth history and in /plan. It counted as debt, so net worth was low
    by twice the credit. Manual accounts are unchanged: their
    balances were entered with either sign (a manual loan entered as a positive
    balance stays debt).
  - **The daily jobs run in order.** Beat starts sync, price refresh and the
    net-worth snapshot on their own timers, so the snapshot could save the day's
    history before that day's sync or prices and stay that way. Sync and price
    refresh (scheduled, and Settings → **Sync Now**) now recompute today's
    balance snapshots and net worth when they finish (whatever order they run
    in, the last one leaves today's row current), and **Run Scheduled Jobs Now**
    runs sync, then prices, then the snapshot, as one task. Two jobs writing
    today's row at once no longer lose the newer numbers to an insert race.

- **Unpriced holdings (C-8; approved).** A manual holding with no price counted
  as $0 on every page, and the daily snapshot saved the lower number into
  history. It now counts at its cost basis (Dashboard, Accounts, Holdings,
  Investments totals, /plan); if a holding has neither (a $0 basis counts as
  unknown), the account keeps its last balance and the snapshot doesn't lower
  it. The holdings page says how many are unpriced. Production has no manual investment accounts, so
  nothing moves there.

- **Rental refunds (C-21; approved).** Money back on a rental expense (a positive
  transaction in a category with RE Expense on and RE Income off) reduces that
  expense instead of counting as rental income, on the property pages, and gets
  a rental-category picker and a **Refund** badge; a negative row in an
  RE-Income-only category (bounced rent) reduces income. Net is unchanged. The
  Properties top card used to drop refunds (and reversed rent) entirely; it now
  nets them, so its Net was too low before. A refunded capital improvement comes
  back out of the return-rate basis. Production had no such rows.

- **Card due estimate (C-10; approved).** A card payment never reduces the
  estimate, even if it isn't flagged as a transfer: it pays the previous
  statement. A balance transfer ("BALANCE TRANSFER", "BAL XFER") counts as a
  charge, though sync flags it a transfer. Refunds still reduce it.

- **Faster dashboard (PERF-1, PERF-2).** Property equity is worked out once per
  page instead of four times, and holdings are read in one query instead of one
  per account.

- **Plan returns compound to the rate you enter (C-17).** 7% a year now grows
  $100k to $107,000 in a year, not $107,229 (it compounded 7%/12 monthly). This
  lowers every projected asset balance slightly (about 6.6% less after 30 years at
  7%). Debt interest still compounds monthly at APR/12, as loans do.

- **Forecast starts from when your balance was read (C-16).** A synced account's
  balance already includes everything up to its last sync, so events due since
  then are added today, and events due on or before that day aren't counted again
  (rent that posted this morning used to be subtracted twice, and a paycheck that
  arrived after a missed sync was skipped). Manual accounts count from today. The
  page warns when a balance is more than a day old (a bank that reports yesterday's
  balance is fine) or its last sync failed, says
  "Balances as of …" when that isn't today, and lists one-time events dated before
  then (not counted) instead of dropping them silently, plus events due today that
  it treats as already in today's synced balance. A balance counts as of the
  earlier of the last sync and the bank's own balance date (stored from the next
  sync on, migration 032), so a broken bank connection that keeps returning an old
  balance is flagged too. Manual accounts still count today's events.
  On the evening you first set the time zone, a balance or net-worth row written
  earlier that evening may carry tomorrow's date; it is replaced the next day.

- **Colours follow the sign (UI-46, UI-38).** Monthly Comparison's spending
  drilldown shows a purchase in red and a refund as green "+", like the dashboard
  drilldown (it was the reverse). Property equity and Plan's projected net worth
  are red when negative.

- **Refresh all prices is faster (PERF-3).** The button and the daily price task
  fetch each ticker once (a fund held in three accounts was fetched three times)
  and up to four at a time.

- **Totals changes (approved; C-14, C-15, C-19).**
  - **Paycheck corrections now reduce Income (C-19).** Money out in an income
    category (a payroll correction or reversal) used to be ignored, so Income
    and Net counted the original paycheck in full. Each income category now
    nets its money in against its money out each month, never below zero, on
    the dashboard, Reports, Monthly Comparison, the drilldowns, both Cash Flow
    Sankeys and the Annual Report. Drilldowns show corrections as red "-$" rows,
    and Monthly Comparison hides an income category whose months all net to 0.
    Nothing moves where no income category has money out; a check of the
    production data on 12-26 found none.
  - **The Annual Report's months add up to the year (C-15).** Spending, Income
    and each category's amount are now the sum of the monthly figures, each
    counted like the dashboard's month. A refund only offsets purchases in its
    own month: a refund in February for a January purchase used to cancel it
    for the year, and now January keeps the purchase. Annual Spending and
    "Income less spending" can move by such cross-month refunds.
  - **Contribution reversals cancel out (C-4).** On savings and investment
    accounts, contributions, employer match and withdrawals now count by
    direction: a contribution reversed (money out in a contribution category)
    reduces contributions instead of adding to them, and a withdrawal put back
    reduces withdrawals. Each account's month is floored at zero, so a reversal
    only offsets its own month (one in a later month leaves the original month
    counted). Drilldowns show reversals as red "-$" rows. Other account
    types count as before. This applies to Net, both Cash Flow Sankeys, Monthly
    Comparison, the drilldowns, the dashboard and Investments charts, Planning's
    defaults and the Annual Report; investment performance uses the signed
    amounts without the floor. A check of the production data on 12-27 found no
    such rows, so nothing moves on deploy.
  - **Monthly Comparison's Avg and MoM Delta leave out the current month
    (C-14),** which is now marked **MTD**. Early in a month the delta used to
    show a big drop on nearly every row. Avg averages the completed months, MoM
    Delta compares last month with the month before, and a new **Total** column
    sums every month shown, the current month included. Monthly values and Net
    don't change.

- **A savings account marked retirement counts as retirement everywhere
  (approved).** The Cash Flow Sankeys and the Annual Report already did; Monthly
  Comparison, the Investments page's contribution trend, the dashboard's savings
  & investments chart and Planning counted it as HYSA/cash. Its contributions now
  show under **Retirement Contributions** on all of them, past months included,
  and Planning starts its balance in the retirement pot instead of cash. Net and
  the overall contribution totals don't change; only which bar or row shows the
  amount. Accounts with type Savings that aren't marked retirement are unaffected.

- **Monthly Comparison now uses the dashboard's rules, so each month's Net
  matches the dashboard (P0-2, C-3; approved totals change).** Only Monthly
  Comparison's numbers move; the dashboard and Reports cards don't (their
  drilldown totals can, see C-2 under Fixed).
  - Spending gains an **Uncategorized** row (money out without a category), which
    it used to leave out. Spending rises by that amount.
  - Net subtracts only contributions paid from income (see the new account
    setting), not payroll TSP/401(k) contributions, which were subtracted from a
    paycheck that already excluded them. Net rises by those contributions. The
    Contributions (Personal) row still shows them.
  - Rental Income and Rental Expense follow each category's Income/Spending flags,
    like every other page; the RE flags only choose the row. A rental category
    with RE Expense on but Spending off no longer reduces Net there (the dashboard
    never counted it).
  - The Net note on the dashboard and Reports card now says "contributions paid
    from income" instead of "non-retirement contributions", and the Cash Flow
    Sankey notes describe the paycheck setting.

- **Fees are no longer treated as transfers.** A new transaction that says
  "transfer", "xfer" or "wire" but is really a fee now counts as spending: "WIRE
  TRANSFER FEE", "ONLINE XFER FEE", "WIRE TRANS SVC CHARGE", "SERVICE CHG WIRE
  OUT", "OUTGOING WIRE CHARGE". A transfer described as "NO FEE", "FEE-FREE" or
  "FEE WAIVED" is still a transfer, and card payments aren't affected. A transfer
  whose destination name contains "fees" ("TRANSFER TO TUITION FEES SAVINGS") is
  now counted as spending; mark it as a transfer if so. This applies to newly
  synced transactions only; existing ones keep their flag. Untick **Transfer** on
  older fee rows to count them.

- **Sync's automatic transfer detection is more accurate (C-12).** This changes
  totals for **newly synced transactions only**, by approval. Transactions already
  in the database keep their transfer flag, because sync sets it once, when it
  first imports a row, and never changes it afterwards. Past months don't change.
  For transactions synced from now on:
  - **Zelle, Venmo, PayPal and Cash App are no longer flagged just for naming the
    app.** They were hidden from every total, so a `PAYPAL *SPOTIFY` charge or a
    Venmo dinner never appeared in Spending. They are now categorized by your
    rules, or shown as Uncategorized. Ones whose description also says "transfer"
    or "xfer" (such as `PAYPAL INST XFER`) are still flagged, as before.
  - **Credit card payments are flagged as transfers.** On the card: a payment
    coming in ("PAYMENT THANK YOU"), but not a refund or reversal. On checking: a
    payment that names a card issuer or a credit card ("CHASE CREDIT CRD AUTOPAY",
    "AMEX EPAYMENT", "CAPITAL ONE CRCARDPMT"), and only when you have an active
    credit card account synced, so the card's purchases are already counted. Bills
    paid by autopay ("GEICO AUTOPAY"), debit-card purchases ("CARD 1234 NETFLIX
    AUTOPAY") and loan payments ("DISCOVER STUDENT LOAN PAYMENT") still count as
    spending. If you also pay a card that isn't synced (for example an Amex), its
    payment from checking is now hidden while another card is synced; mark it as
    not a transfer, or link the card. A card payment the pattern misses is counted
    as before.
  - **On a savings or investment account, a rule into a contribution, employer
    match or withdrawal category wins over a "transfer" description.** With a rule
    such as `ONLINE TRANSFER` → a HYSA contribution category, new HYSA deposits
    arrive categorized and counted in Saved & invested instead of hidden. The
    checking side stays flagged even if the same rule matches it, so the move is
    counted once. A rule into any other category doesn't change the flag.
  - The current month can be mixed: rows synced before the deploy keep the old
    treatment. Fix them with bulk update on the Transactions page if needed.

- **Dashboard totals now leave out accounts with "Show Txns" turned off (C-1).**
  This changes reported totals, by approval. The dashboard's Total Income, Total
  Spending, Net and Spending by Category counted every active account, while
  Reports, the Budgets page and the dashboard's own Budget widget left out
  accounts with "Show Txns" off, so the same month could show two different
  spending totals on one page. The dashboard now matches the others, and its
  Income and Spending drilldowns list the same transactions as the cards. If you
  have accounts with "Show Txns" off, the dashboard's income, spending and net for
  the month drop by what those accounts contributed. Savings and investment
  contributions still count every account, as before. No data changes; turn "Show
  Txns" back on for an account to include it again.

- **Faster transaction queries by category and by account and date (PERF-4).**
  Migration 029 adds two database indexes. See Migration below.

- **The CSV transaction export has two new columns at the end: `Hidden` and
  `Account Active`.** The export has always included hidden transactions and
  transactions in disabled accounts, which the app's totals leave out, with no way
  to tell them apart, so a spreadsheet sum didn't match the app (B-21). Filter
  `Hidden = No` and `Account Active = Yes` to match the totals. The existing six
  columns keep their names and positions, every row is still exported, and the
  export URL and its `account_id`, `start_date` and `end_date` parameters are
  unchanged.
- **New optional setting `SESSION_MAX_AGE_DAYS`** (default 14, allowed 1-365): how
  long a login lasts. The default is the lifetime sessions already had, so nothing
  changes unless you set it.

- **Faster dashboard, investments page and military calculator.**
  - The dashboard's S&P 500, Nasdaq and Dow figures are fetched in parallel with
    an 8-second limit and reused for 15 minutes, instead of three back-to-back
    Yahoo calls on every load. If Yahoo fails, the dashboard tries again after
    2 minutes rather than on every load.
  - The TSP price file is downloaded at most once an hour (it changes once a
    day) instead of on every investments page load, and a TSP outage now costs
    one 15-second attempt every 5 minutes instead of a 30-second wait per TSP
    holding. **Refresh all prices** still downloads fresh prices. Each ticker's
    one-year price history for the performance table is reused for an hour.
  - The military calculator sends monthly detail rows only when **Details:
    Monthly** is selected. A typical two-path comparison went from 1.9 MB and
    0.6 s per recalculation to 151 KB and 0.1 s.
  - Responses are compressed (zstd or gzip), typically 5 to 17 times smaller.
  - Static files (CSS, JavaScript) are linked with a version stamp and cached
    by the browser for a year; a deploy that changes a file changes its link.
  **Deploy note:** the compression setting is in the `Caddyfile`, so recreate
  Caddy after pulling: `docker compose up -d --force-recreate caddy`.
- Rebuilt `app/static/vendor/tailwind.css`. It was missing one unused utility class,
  so nothing visible changes.

### Security

- **Property listing refresh fetches only Zillow and Redfin (B-9).** The server
  used to fetch whatever URL was saved as the listing URL and follow any redirect,
  so a listing URL could make it request internal services such as Redis or the
  Docker socket proxy. It now requests only `zillow.com` / `redfin.com` (and their
  subdomains) over http(s), with no credentials or unusual ports, and checks every
  redirect hop against the same list. A property whose saved URL isn't a Zillow or
  Redfin link keeps the URL and its value; **Refresh** explains that only Zillow
  and Redfin can be refreshed, and manual value updates work as before.
- **Payment and listing links must be http(s) (B-9).** A `javascript:` or `data:`
  link saved as an account's payment URL or a property's listing URL was rendered
  as a clickable link. Saving one now returns an error. Links saved earlier stay in
  the database, but anything that isn't http(s) is no longer rendered as a link
  (Payments page, Properties list and property detail).
- **Regex category rules can't freeze the app (B-10).** A rule like `(a+)+$`
  could stall every request while categorizing. Regex rules now run with a 50 ms
  limit per description (using the `regex` package), and a rule that times out is
  skipped for the rest of that run and logged. Saving a regex rule that can't
  finish within the limit is refused with an explanation. Existing rules keep
  matching exactly as before; a stored rule that is that slow is skipped instead of
  hanging. **Deploy note:** this adds the `regex` dependency, so rebuild all three
  images (`docker compose build migrate app worker`). Until the images are rebuilt,
  the code falls back to Python's `re` without the time limit.
- **Login no longer blocks other requests (B-10).** The PBKDF2 password check runs
  in a worker thread instead of on the event loop.
- **Oversized uploads are refused before they are read (B-11).** The CSV history
  import (5 MB) and PDF receipts (10 MB) checked their size only after the whole
  upload had been written to disk. A request over the limit is now refused as soon
  as its declared size, or the bytes received so far, pass it, with the same
  messages as before.
- **Changing the login credentials signs out existing sessions (B-12).** A session
  cookie stayed valid for its whole 14 days after `AUTH_PASSWORD` was changed.
  Sessions now carry a keyed fingerprint of the credentials they were made with,
  so changing `AUTH_PASSWORD` or `AUTH_USERNAME` (or `SECRET_KEY`, as before) signs
  every existing session out. **Deploying this doesn't sign anyone out:** a session
  from before the upgrade is accepted once and bound to the current credentials.
  Login also starts a fresh session.

- **Patched vulnerable dependencies.** `certifi` 2026.7.22 → 2026.11.20, `urllib3`
  2.7.0 → 2.8.1 and `soupsieve` 2.9.2 → 4.1.5, which clears all 9 known `pip-audit`
  findings. No other pins changed. These are used for HTTPS certificate checks
  (SimpleFIN, TSP, Zillow), yfinance price lookups, and HTML parsing (Zillow);
  the app never uses the soupsieve CSS selectors those CVEs affect. The CI
  dependency audit now fails the build on any known vulnerability. **Deploy note:**
  dependency changes need all three images rebuilt (`docker compose build migrate
  app worker`); there's no migration. After deploying, run a sync and a price
  refresh to confirm SimpleFIN, TSP and yfinance still work.

- **Startup refuses every documented placeholder secret, not just the defaults.**
  Previously only `SECRET_KEY=change-this-in-production` and `AUTH_PASSWORD=admin`
  were rejected, so the example values in `.env.example` and the README booted, and
  anyone who knew the example `SECRET_KEY` could forge a logged-in session cookie.
  The app and worker now refuse to start when `SECRET_KEY` is empty or any shipped
  placeholder, or when auth is enabled and `AUTH_PASSWORD` is empty or any shipped
  placeholder (case and surrounding whitespace ignored). An empty plain-text
  `AUTH_PASSWORD` used to accept an empty login. A `SECRET_KEY` shorter than 32
  characters only logs a warning at startup, so existing installs with a real but
  short key keep booting. **Deploy note:** no action is needed unless your `.env`
  still has a placeholder; if the app or worker then fails to start, set a real
  value (see README) and start them again.

### Fixed

- **UI quick wins (v0.2).**
  - **Confirmations** before Disconnect SimpleFIN, Re-apply Rules (which also
    shows a spinner), and deleting a receipt or a forecast event (UI-6).
  - **Success messages** after saving or deleting a budget, an account, a
    forecast event, a receipt, a manual transaction, the plan, a property value
    or the time zone, and after merging, deleting or disconnecting (UI-14). The
    message travels in its own short-lived signed cookie (`ft_flash`), so the
    login session's lifetime is unchanged.
  - **Stat rows** stack on phones instead of scrolling sideways (UI-31).
  - **Drilldowns** open at once with a spinner, and say so if loading fails (UI-32).
  - **Export CSV** on Transactions exports the transactions matching the filters
    (hidden ones and disabled accounts included, as before); it sits next to
    Apply. Settings → Export CSV still exports everything (UI-33). A malformed
    category in a Transactions URL is now ignored instead of a 404.
  - **Account page:** Merge and Delete moved to a "Danger zone" at the bottom,
    plus a **View all transactions** link on active accounts (UI-34).
  - **Shortcuts:** a category's transaction count opens those transactions
    (and now counts only the ones that list shows: active accounts with Show
    Txns on);
    **+ Budget** on Unbudgeted Spending rows; Holdings' Back goes to
    Investments (UI-35).
  - **Last sync** shows your local time and how long ago, on Settings and next
    to the dashboard's Sync Now (it was a raw UTC timestamp) (UI-36).
  - **Polish:** the forecast forms have labels, the rental month picker shows
    month names, the Plan page lost a developer note, and dialog close buttons
    have accessible names (UI-39).

- **UI bug batch (v0.2).**
  - **Accounts:** every row has its full menu (Switch to Manual was missing until
    a row was edited), and the row menu opens toward the free space so it isn't
    cut off (UI-1, UI-26). The Transactions list and an edited row share one
    template too.
  - **Transactions:** bulk select keeps working after Edit, Hide or Reset to
    Auto on a row (UI-2). Quick filters change only their own filter and keep
    search, account and the rest; the filter form updates to match and has a
    new **Amount** filter (all / money out / money in) (UI-3). Back
    after filtering no longer risks showing the table without the page
    (`Vary: HX-Request`, UI-22).
  - **Budgets:** saving or deleting a budget stays on the month you're viewing
    (UI-4).
  - **Payments:** **Set Link** opens the account's edit dialog right there
    (it went to a page with no way to set the link); the account page has an
    **Edit** button too (UI-5).
  - **Properties:** Update Value reloads the page, so stats, equity and the
    chart show the new value, and the `$` prefix is styled (UI-25). A second
    value update on the same day replaces that day's point instead of adding a
    duplicate; the chart shows one point per day for older duplicates too (UI-30).
  - **Charts:** pie tooltips show dollars and the share ("$250.00 (25.0%)"),
    and pies with more slices than colours get distinct extra colours (UI-11).
    Time axes pick days, months or years to fit the range, and the Forecast and
    account-performance tooltips show a date and a dollar amount (UI-27).
  - **Annual report:** the transaction panel opens on click only; hovering over
    amounts no longer covers the table (UI-45).
  - **Dashboard forecast widget** shows the forecast page's notices (stale
    balance, past one-time events) and the balance's as-of date.
  - **Settings → Time Zone** can be set back to "Not set" (the server's clock).

- **Categories nest one level.** Editing a category that has subcategories to
  give it a parent (making three levels) is refused with a message.
- **Payments drilldown** returns 404 for a malformed account ID, like every
  other page (it returned 400).

- **Small UI fixes.**
  - Monthly Comparison colors a rise in Spending or Rental Expense red and a fall
    green (it showed every increase green); no change shows in grey.
  - A property's **Update Value** field accepts any amount, such as 552,500 (it
    only allowed multiples of 1,000).
  - The sidebar highlights **Investments** on holdings pages.
  - The "N total transactions" count on the Transactions page updates when you
    filter.
  - Opening a month older than a year on Reports (for example from the Annual
    Report) shows that month in the month picker instead of the current one.
  - A category's rule-count badge updates as soon as you add, edit or delete a
    rule.
  - Toggling **Show Txns** on Accounts no longer reloads the page. The toggle
    sends the state it shows and flips back if the request fails, so it can't
    drift out of step with the saved setting.
  - Going Back to a filtered Transactions page that the browser no longer has
    cached shows the full page instead of just the table.

- **Spending drilldown totals match the Spending card (C-2).** A category whose
  refunds exceed its purchases in a month adds 0 to the card, but the drilldowns
  (dashboard, Reports and Monthly Comparison) subtracted the extra refund, so
  their total was lower. They now total the card's way; the refund rows are still
  listed. Monthly Comparison's Spending drilldown also includes uncategorized
  transactions now.
- **Monthly Comparison's Contributions (Personal) drilldown.** Clicking a month
  in that row listed employer match too, so the list added up to more than the
  row; it now shows only your own contributions (an old link without a bucket
  still shows both).

- README's manual deploy steps still used the unquoted `pg_dump` command, which
  expands `$POSTGRES_USER` in the host shell; when it isn't set there, pg_dump
  connects as `root`, fails, and leaves an empty backup file. It now uses the
  quoted `sh -c` form.
- **Category settings the totals can't honor are refused and highlighted (C-13).**
  - A category that counts as both income and spending is treated as spending
    only, so its income is ignored. A contribution, employer match or withdrawal
    category that also counts as spending or income is counted twice (for example,
    a $2,000 HYSA withdrawal also added $2,000 to Spending).
  - Saving a category with such flags now returns an error explaining what to
    change, and the Categories page marks existing ones with **⚠ Check flags** and
    the reason. An existing conflicting category can still be renamed or recolored
    without touching its flags.
  - Choosing an Investment Flow Type in the form clears and disables the income
    and spending boxes (going back to None restores them). A new category starts
    with only **Spending** ticked.
  - **No saved category is changed.** A conflicting one keeps its flags, and its
    totals, until you change them. Changing a category's flags changes every past month
    that uses it, so that's left to you.
  - On a **fresh install**, the default Income category now counts as income (it
    showed $0, because it also counted as spending), Transfer counts as neither,
    and Transfer's default rules no longer include Zelle, Venmo or PayPal. Existing
    installs aren't affected: default categories are only created when there are
    none.

- **The per-holding "refresh price" button shows what happened (UI-19).** It saved
  the new price but the page didn't change, and a failed lookup showed nothing. A
  holding that already had a price was even treated as refreshed when the lookup
  failed. Now a successful refresh reloads the page, and a failure shows "Could not
  fetch a price for TICKER. The previous price was kept." in the error toast. The
  button has a label for screen readers and is disabled while it runs.
- **The dashboard's Liabilities trend line is red when debt grows (UI-20).** It
  used the same colours as assets, so rising debt was drawn green. Falling debt
  is now green.
- **The Payments calendar highlights a due payment on hover again (UI-29).** Its
  hover colour used an opacity step Tailwind doesn't generate, so it did nothing.
- **Sync Now, Refresh Prices and Re-apply Rules can't be started twice (UI-8).**
  Each button is disabled until its request finishes.

- **Sync shows SimpleFIN's own error messages (B-5).** SimpleFIN reports problems
  such as "this connection needs to be re-authenticated" in a top-level `errors`
  list, which was ignored, so the sync looked clean while an institution stopped
  updating. Manual sync now shows those messages in a warning on the success
  result, and both manual and scheduled syncs save them as the last sync error on
  the Settings page. A sync with no messages still clears the last error.
- **A failed final save during manual sync no longer returns a 500 (B-6).** When
  the sync's database commit failed, recording the error reused the failed
  session and crashed. The session is now rolled back first, the error is saved
  as the last sync error, and the page shows the failure. If even that save fails,
  the error is logged and the page still shows it.
- **Chart labels with quotes, backslashes or `&` show correctly (B-8).** Category
  names, investment asset classes and tickers were written into chart scripts as
  HTML-escaped text inside JavaScript strings, so "Kid's Stuff" showed as
  "Kid&#39;s Stuff", and a backslash or line break broke the chart. They are now
  JSON-encoded. Monthly report category chart and both Investments allocation
  charts.
- **New SimpleFIN accounts get the right type more often (B-20).** Account-type
  detection matched keywords inside other words, so "SavorOne Card" became
  savings ("sav") and "Tiara" looked like an IRA. It now matches whole words, checks
  credit cards before savings, and ignores "credit union" in account names. This
  only affects accounts created by future syncs; existing accounts keep their type.

- **Edit dialogs keep your input when a save fails.** The account and category
  dialogs closed as soon as you clicked Save, before the server answered, so a
  validation error threw away what you had typed. They now stay open and show the
  error, and close only after a successful save. Saving an account also updates
  its row in the list right away instead of after a reload.
- **Pages answer bad input with an error instead of crashing (500).**
  - A malformed ID in a URL (for example `/transactions/not-a-uuid/edit`) returns
    404 on every route.
  - Choosing a category, parent category, or loan account that doesn't exist
    returns 400 instead of a database error.
  - A category can no longer be made its own parent or be nested under a
    subcategory. The form already only offered top-level categories.
  - A property purchase date that isn't a valid date returns 400.
  - `period=` values outside 1900-9998, or with a month outside 1-12, on
    `/budgets` and `/reports` show the current month, the same as other
    unreadable periods.
  - Holdings reject tickers longer than 20 characters, unknown price sources,
    and a cost basis per share of $10 billion or more (a tiny share count with a
    normal cost basis), each with a message.
  - The net-worth history CSV import accepts rows with trailing commas, and it
    ignores a non-numeric `Content-Length` header. The 5 MB limit is now also
    checked on the uploaded file itself, not only on that header.
  - A password with non-ASCII characters (for example `ä` or an emoji) is
    checked instead of crashing the login page. Existing passwords and hash
    formats work as before.
- Deleting a category's confirmation now says that its subcategories become
  top-level categories, which is what already happened.
- **"Refresh from Zillow/Redfin" no longer says "Value updated" when nothing
  changed.** If the site blocked the request or the page had no usable estimate,
  a property that already had a value still showed "Value updated". It now shows
  an error that says the value was not changed, along with the current value and
  when it was last updated. A property without a listing URL gets a message
  asking for one.
- **Number fields reject `NaN`, `Infinity`, and out-of-range values.** Budget
  amounts, forecast event amounts, Plan rates and contributions, and amounts in the
  net-worth history CSV import were read with a parser that accepts `NaN` and
  `Infinity`. Some of those were saved, and every page that then added them up
  failed. They now use the app's shared money parser: bad values get a clear error
  (or, in the CSV import, are treated like any unreadable cell), and nothing is
  saved. These fields also accept `$` and thousands separators now (`$1,250.50`).
- **A bad Plan setting can no longer break the Plan page.** Projection years were
  only limited by the form, so a value like 9000 could be saved, and every later
  visit to `/plan` failed. Projection years must now be a whole number from 1 to
  50, a rejected form no longer half-applies its other fields, and a value saved
  before this fix is capped at 50 when the page loads.
- **Bad scraped prices and home values are no longer saved.** A TSP price of
  `NaN` or `Infinity` in the DailyTSP file was stored as the fund price and the
  holding's last price, which broke every page that adds up holdings. A Zillow
  or Redfin estimate of `0` (or `NaN`, or an impossible amount) replaced the
  property's value, setting its equity to $0 in net worth. TSP prices must now be
  finite, positive, and under $100,000, and scraped home estimates must be
  between $1,000 and $1 billion; anything else is skipped and the stored value
  stays as it was. If the first number found on a Zillow or Redfin page is
  unusable, the rest of the page is now tried in order instead of giving up; a
  page whose first value is usable gives the same result as before. The latest
  TSP prices now come from the newest date in the
  file rather than its last row, so a file sorted newest-first no longer gives
  an older day's prices. Values you enter by hand are unchanged.
- **Clearing a transaction's category now sticks.** Setting a transaction to
  Uncategorized (from its edit row, or in bulk) was undone the next time you added,
  edited, or deleted any category rule, or used Re-apply Rules, because the app
  couldn't tell "you cleared it" apart from "no rule matched when it was imported".
  A category you choose by hand, including Uncategorized, is now remembered and
  left alone by rules. **Reset to Auto** now also appears on transactions you set
  to Uncategorized, and releases them back to the rules. Existing transactions are
  unchanged: ones you cleared before this update aren't marked yet, so clear them
  once more if a rule keeps re-categorizing them.
- **Sync no longer undoes your account edits.** Every sync used to reset an
  account's name to the bank's name and turn disabled accounts back on, which put
  them back into net worth, spending, and every other total. Sync now uses the
  bank's name only when it first creates an account, and never changes whether an
  account is enabled. Disabled accounts still import transactions and balances in
  the background, so their history is complete if you re-enable them. If a sync
  re-enabled an account you had disabled, disable it again once after deploying;
  it now stays disabled. Renamed accounts keep your name from now on.
- **A failed nightly database backup can no longer delete good backups.**
  `scripts/backup_db.sh` used to write the dump straight to its final
  `*.sql.gz` name, so a failed or interrupted `pg_dump` left an empty or truncated
  file that counted toward the 7-day retention and pushed real backups out. Dumps
  are now written to a temporary `.partial` file and kept only if they pass
  `gzip -t`, are at least `MIN_BACKUP_BYTES` (default 1024), and contain pg_dump's
  completion marker. A failure logs an `ERROR:` line in `logs/db_backup.log`, exits
  non-zero, and leaves existing backups untouched. The "db is running" check no
  longer passes when the db container is stopped. Pruning no longer aborts the run
  while the `weekly/` folder is still empty (fresh installs before the first Sunday).
  Deploy: `git pull` is enough for this part; cron runs the script from the repo.
- Deleting an account no longer says the typed name doesn't match when the stored
  name contains a double space or another invisible character. Some SimpleFIN names
  have them, for example `Thrift Savings Plan  Uniformed Services`, and browsers show
  them as a single space. The check now ignores whitespace differences you can't
  see; spelling and capitalization still have to match.
- README update steps now rebuild the `migrate` image along with `app` and `worker`.
  Rebuilding only `app` and `worker` left an old `migrate` image that fails against
  a newer database (`Can't locate revision`), which keeps the app and worker from
  starting. The steps also stop `app`/`worker` before `git pull` and check the
  migration revision afterward.

### Migration

- Revision **033** adds `transactions.notes` (text, nullable) for transaction
  notes. Additive, no downtime; sync never writes it. `downgrade()` drops it (and
  the notes).

- Revision **032** adds `accounts.last_balance_date` (date, nullable): the bank's
  as-of date for the last synced balance, set by every sync from then on. Additive,
  no downtime; `downgrade()` drops it.
- Revision **031** adds `plan_settings.monthly_mortgage_payment` (server default
  0.00) and `plan_settings.mortgage_interest_rate` (server default 6.00). Additive,
  no downtime; with a payment of 0 the saved plan projects its mortgage flat, as
  before. `downgrade()` drops both columns (losing only those settings). Deploy
  with `scripts/deploy.sh` (it rebuilds all three images and runs the migration).
- Revision **030** adds `accounts.contributions_from_paycheck` (boolean, server
  default false) and sets it to true on every account with `is_retirement`, the
  old Net rule, so no total changes on deploy. Additive, no downtime; the deploy
  script runs it. `downgrade()` drops the column (losing only the setting).
  Rollback note: run the downgrade with the new image before checking out the old
  commit.
- Revision **029** adds two indexes, `ix_transactions_category_id` and
  `ix_transactions_account_id_date`. It's additive, changes no data, and builds in
  seconds on a single user's database. Run `alembic upgrade head` as usual (the
  standard deploy steps already do). `downgrade()` drops just those two indexes.
- Revision **028** adds `transactions.category_locked` (boolean, default false). It's
  additive, needs no downtime, and every existing row gets false, so nothing
  changes for existing data. Run `alembic upgrade head` before starting the new
  app/worker. `downgrade()` drops the column; older code then ignores the lock.
- Revision **027** adds the empty `deleted_simplefin_accounts` table. It's additive,
  needs no downtime, and changes no existing rows. Run `alembic upgrade head` as
  usual before starting the new app/worker (sync reads the new table).

- **Cash Flow** Sankey diagram on the Reports page for the selected month: income by
  category flows into Income, then out to Spending (by category), Saved & invested, and
  Surplus. Saved & invested splits into Retirement, Employer match, Brokerage, and
  HYSA / savings, using the same account-type rules as the Investments page's
  contribution trend chart. Brokerage and HYSA contributions come out of Income;
  retirement contributions and employer match are payroll-funded, so they enter from
  their own "Payroll deductions" and "Employer match" sources and don't change Income
  or Surplus. If outflows exceed income, a "From savings" source shows the shortfall.
  Income, Spending, and Surplus match the Monthly Summary card exactly. Hover a band
  for its amount and share of income. Labels show the name with the amount on a
  second line, and the side margins are measured to fit the longest label so
  nothing is clipped; on narrow screens the chart scrolls sideways.
- The same **Cash Flow** Sankey on the Annual Report for the selected year (or
  year-to-date). Income and Spending match the annual totals; "left over" is after
  Brokerage/HYSA contributions, so it differs from "Income less spending", which is
  before contributions. Withdrawals aren't shown. Annual report categories now carry
  their category color. Rendered as dependency-free SVG
  (`app/static/js/cash-flow-sankey.js`); no new frontend packages. No migration or
  configuration changes.

## v0.1 - 2026-09-06

First tagged release. A self-hosted personal finance dashboard for private, single-user
use on a local network, covering account balances, net worth, spending, investments,
budgets, and payment reminders — plus a full security and reliability hardening pass.

### Added — Accounts and transactions

- SimpleFIN Bridge integration for automatic account syncing, with a configurable
  sync interval and a Celery-backed scheduler.
- Manual accounts for institutions SimpleFIN can't reach, including manual balance updates.
- Per-account manual/auto sync toggle, so a synced account can be paused and resumed
  without losing its link.
- Merge accounts, for folding a manual or superseded account's history into the
  account that replaced it (transactions, holdings, balance snapshots, and linked
  property loans all move across).
- Manual transaction entry and editing.
- Transaction categorization with keyword-based auto-categorization and seeded
  default categories.

### Added — Reporting and planning

- Dashboard with net worth tracking and balance history.
- CSV import of historical net worth snapshots (assets, liabilities, net worth, and
  retirement balances by date), for seeding history predating the app.
- Monthly report table covering income, spending, savings, and rental income.
- Spending trendlines.
- Budgets, with spending calculations that account for credits and refunds.
- Net worth projection planner with configurable per-asset-class return rates,
  monthly contributions, and employer match.

### Added — Investments and property

- Investment holdings tracking with price refresh via yfinance.
- Contribution trend reporting and a retirement/taxable account distinction.
- Property tracking, including linked loan accounts.
- Payment reminders with a calendar view, due dates, and statement close dates.

### Security

- Authentication enabled by default, with the app refusing to boot if it is on and
  the password is still the placeholder default.
- PBKDF2-HMAC-SHA256 password hashing (600k iterations, random salt) via
  `scripts/hash_password.py`, replacing plaintext/unsalted-SHA256 storage.
- Dedicated `ENCRYPTION_KEY` for SimpleFIN credential encryption, separated from the
  session-signing `SECRET_KEY` so either can be rotated independently. The app refuses
  to boot without it.
- SimpleFIN credentials stripped from logs, stored error messages, and the Settings UI —
  previously they could leak into `last_sync_error` and rendered pages on ordinary
  sync failures.
- Rate limiting on `POST /login` (5/minute, Redis-backed).
- CSRF defense-in-depth: `Origin`/`Referer` checked against `Host` on all
  state-changing requests.
- CSV import validation — 5 MB size cap checked before read, plus extension and
  encoding checks.
- HTTPS via a bundled Caddy reverse proxy using its own internal CA, intended for
  LAN/VPN-only access. The app container no longer publishes a host port and is
  reachable only through the proxy.
- Containers run as a non-root user.
- Dependencies pinned via a `pip-compile`-generated lockfile.

### Added — Operations

- Automated Postgres backups (`scripts/backup_db.sh`) with 7 daily / 4 weekly
  retention, installable on a cron schedule via `scripts/install_db_backup_cron.sh`.
- Docker volume backup and restore (`scripts/backup_docker_volumes.sh`,
  `scripts/restore_docker_volumes.sh`) for the Caddy CA and Uptime Kuma config,
  which have no other backup path.
- Real `/health` endpoint that checks database and Redis connectivity and returns
  503 on failure, replacing a check that always reported healthy.
- Uptime Kuma dashboard and Dozzle log viewer, both reaching Docker through a
  restricted read-only socket proxy rather than the raw Docker socket.
- Boot-order systemd unit (`scripts/install_boot_unit.sh`) that re-applies
  `depends_on` ordering after a host reboot, working around the Docker daemon
  restarting containers directly and bypassing it.
- Startup retry logic for the initial database connection and category seeding, so a
  DNS or network blip during boot no longer crashes the app process.
- Structured logging and improved exception handling across sync and background tasks.

### Known limitations

- Off-box/offsite backup copying is not yet implemented; backups are written to the
  host filesystem only.
- Designed for single-user, LAN-or-VPN-only deployment. Do not expose it directly to
  the public internet.

[Unreleased]: https://github.com/samteplov/lantern-finance/compare/v0.3.1...HEAD
[v0.3.1]: https://github.com/samteplov/lantern-finance/compare/v0.3.0...v0.3.1
[v0.3.0]: https://github.com/samteplov/lantern-finance/releases/tag/v0.3.0
