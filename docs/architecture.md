# Architecture

Lantern is a server-rendered web app for one household. A FastAPI
process renders HTML pages with Jinja2. HTMX swaps parts of a page without a
JavaScript framework. A Celery worker runs the bank sync and other scheduled
jobs. PostgreSQL holds the data, and Redis carries the job queue.

- [Containers](#containers)
- [A request](#a-request)
- [Code layout](#code-layout)
- [Calculations](#calculations)
- [Bank sync](#bank-sync)
- [Scheduled jobs](#scheduled-jobs)
- [Deploys and versions](#deploys-and-versions)
- [Design rules](#design-rules)

The database tables are in [database.md](database.md); how every total is
defined is in [metrics.md](metrics.md).

## Containers

The Docker Compose setup, as it runs on a home server:

```mermaid
flowchart LR
    browser([Browser]) -- "HTTPS :443" --> caddy
    subgraph host [Docker Compose]
        caddy[Caddy<br/>TLS, compression]
        app[app<br/>FastAPI + Uvicorn]
        worker[worker<br/>Celery worker + beat]
        migrate[migrate<br/>alembic upgrade head<br/>runs once, exits]
        db[(PostgreSQL 16)]
        redis[(Redis 7)]
        kuma[Uptime Kuma]
        dozzle[Dozzle<br/>log viewer]
        proxy[docker-socket-proxy<br/>read-only]
        caddy --> app
        caddy -- ":3001" --> kuma
        caddy -- ":8081" --> dozzle
        app --> db
        app --> redis
        worker --> db
        worker --> redis
        migrate --> db
        kuma --> proxy
        dozzle --> proxy
    end
    worker -- "bank data" --> simplefin[(SimpleFIN Bridge)]
    worker -- "prices" --> markets[(Yahoo Finance,<br/>TSP site)]
    app -- "prices, listing values" --> markets
```

- `migrate`, `app` and `worker` run the same image, `finance-tracker:<version>`
  (the name from before the app was called Lantern; existing servers rely on it).
  `migrate` must exit 0 before the other two start.
- Only Caddy publishes ports. The app, the database and Redis are reachable only
  inside the Compose network.
- Uptime Kuma and Dozzle are optional monitoring. They read container state
  through a socket proxy that allows no write calls.
- On a hosting platform the same image runs as a web service, a worker service
  and a release or pre-deploy command, with the platform's Postgres and Redis
  ([deploy guides](deploy/README.md)).

## A request

```mermaid
flowchart TB
    req([HTTP request from Caddy]) --> upload
    subgraph mw [Middleware, outermost first]
        upload[UploadSizeLimit<br/>refuses oversized uploads before reading them]
        timing[RequestTiming<br/>one app.timing log line per request]
        csrf[CSRFOriginCheck<br/>unsafe methods: Origin or Referer must match Host]
        flash[Flash<br/>one-time messages in a signed cookie]
        session[Session<br/>signed login cookie]
        auth[AuthRequired<br/>redirect to /login, or 401 + HX-Redirect for HTMX]
        limit[SlowAPI<br/>rate limits, counted in Redis]
        upload --> timing --> csrf --> flash --> session --> auth --> limit
    end
    limit --> router[Router in app/routers]
    router --> service[Services in app/services]
    service --> orm[(SQLAlchemy async<br/>PostgreSQL)]
    router --> tmpl[Jinja2 template<br/>full page or HTMX partial]
    tmpl --> resp([HTML response])
```

- A full page renders `app/templates/<page>/index.html`. An HTMX request gets a
  fragment from `app/templates/<page>/partials/`.
- Public paths (`/login`, `/static`, `/health`, `/health/jobs`) skip the login
  check. Everything else needs a session.
- An HTMX action that changes data answers with `HX-Refresh` or `HX-Redirect` on
  success, or a 4xx/5xx plain-text message that the page shows as a toast.

## Code layout

```text
app/
  main.py            app, middleware, routers
  config.py          settings from the environment
  routers/           one module per page: thin, parse input, call services, render
  services/          the logic: calculations, sync, categorizer, forecast, plan, ...
    calc/            CalculationService, split by area behind calculations.py
  models/            SQLAlchemy models
  templates/         Jinja2 pages and HTMX partials
  static/            JS, CSS; vendor/ holds the built Tailwind/DaisyUI, HTMX, Chart.js
tasks/               Celery app, beat schedule and tasks
alembic/versions/    numbered migrations 001...
scripts/             deploy, backups, restore check, ERD and demo-data generators
tests/               pytest and node:test suites
```

Routers stay thin. A route parses and validates its input (IDs with
`app/ids.py`, money with `app/money.py`, months with `app/periods.py`), calls a
service and renders a template. The services hold the rules, so the dashboard,
reports and CSV export all get the same answer.

## Calculations

```mermaid
flowchart LR
    subgraph pages [Pages]
        dash[Dashboard]
        rep[Reports, drilldowns,<br/>Sankey, Annual Report]
        inv[Investments]
        bud[Budgets]
    end
    facade["CalculationService<br/>(services/calculations.py)"]
    dash --> facade
    rep --> facade
    inv --> facade
    bud --> facade
    facade --> balances[calc/balances<br/>net worth, liabilities]
    facade --> cashflow[calc/cash_flow<br/>income, spending]
    facade --> comparison[calc/comparison<br/>month by month]
    facade --> budgets[calc/budgets]
    facade --> flows[calc/investment_flows<br/>contributions, match]
    facade --> market[calc/market]
    cashflow --> filters[calc/filters<br/>what counts as income or spending]
    flows --> helpers[calc/flows<br/>signed, floored flow amounts]
```

`CalculationService` combines one mixin per area. A new query uses the shared
conditions in `calc/filters.py` rather than spelling out the category flags
again. Each category is netted per month and floored at zero before
subcategories roll up into their parents (`services/category_rollup.py`), so a
total never depends on how the category tree is arranged. Two test suites
guard the numbers: `tests/test_totals_consistency.py` checks that the pages
agree with each other, and `tests/test_totals_characterization.py` pins today's
totals in `tests/golden/totals.json`.

## Bank sync

```mermaid
sequenceDiagram
    participant W as worker (SyncService)
    participant S as SimpleFIN Bridge
    participant DB as PostgreSQL
    W->>DB: read the encrypted access URL, decrypt with ENCRYPTION_KEY
    W->>S: GET /accounts (balances and transactions)
    S-->>W: accounts, transactions, institution errors
    loop each account, inside its own savepoint
        W->>DB: create the account once (sync never renames it later)
        W->>DB: insert new transactions, unique per (account, simplefin_id)
        Note over W,DB: user edits (category, description, hidden,<br/>transfer) are never overwritten
        W->>DB: categorize new rows with the rules, decide is_transfer
        W->>DB: balance snapshot
    end
    W->>DB: net-worth snapshot, job status
```

One account failing rolls back only that account. A deleted account leaves a
tombstone so sync doesn't recreate it. Rule re-runs skip transactions whose
category was set by hand (`category_locked`). Details:
[sync integrity](sync-integrity-migration.md) and
[account deletion](account-deletion.md).

## Scheduled jobs

Celery beat runs inside the worker (`celery -A tasks worker -B`), so exactly one
worker process may run. Beat's schedules are intervals in UTC, so the daily
jobs don't use one:

```mermaid
flowchart TB
    beat[beat: every 15 minutes] --> check{"run_daily_jobs_if_due:<br/>past DAILY_JOBS_HOUR in the<br/>household time zone, and<br/>today not yet claimed?"}
    check -- no --> done([nothing to do])
    check -- yes --> claim["claim today in AppSettings<br/>daily_jobs_last_date = date|running"]
    claim --> sync[bank sync] --> prices[price refresh] --> snap[net-worth snapshot<br/>and daily balances]
    snap --> mark["date|done"]
    manual[Settings: Run Scheduled Jobs Now] -- "same claim, forced" --> claim
    interval["SYNC_INTERVAL_HOURS < 24:<br/>extra interval sync"] --> sync2[bank sync only]
```

- The claim is atomic, so two checks, or a check and the Settings button, never
  run at the same time. A restart doesn't repeat a day, and a server that was off
  at that hour catches up. A run that died is retried after two hours.
- Each job records its last success or failure (`services/job_status.py`).
  `/health/jobs` answers 503 when one is overdue, and Settings shows the details.
- Tasks run async code with `asyncio.run` and a per-run database engine
  (`task_session()`), never the web app's engine.

## Deploys and versions

`scripts/deploy.sh` builds `finance-tracker:<git describe>` while the site is
still up. It then stops the app and worker, migrates with the new image, tags
it `finance-tracker:current` and starts it. Compose and the boot unit always
start `current`, so a reboot can't start a different version. The newest three
versions are kept for rollback. Runbook: [operations](operations.md#deploying-an-update).

## Design rules

These hold everywhere, and tests enforce most of them:

- **Money is `Decimal`.** Columns are `Numeric(12, 2)`. User input goes through
  `parse_money`, which refuses NaN and Infinity.
- **Time.** Stored timestamps are naive UTC from `utcnow()`. "Today" is
  `local_today()` in the household time zone set on the Settings page.
- **Migrations add, never destroy.** New columns are nullable or have defaults,
  nothing is dropped or renamed, and every migration has a working `downgrade()`.
- **Sync never overwrites a user's edit.**
- **Secrets.** The SimpleFIN credential is encrypted at rest and left out of the
  data export. `/health` and `/health/jobs` never show details.
- **No CDN.** Every script and stylesheet is vendored, so a page works with no
  outside network access.
