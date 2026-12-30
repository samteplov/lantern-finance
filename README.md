<div align="center">

<img src="docs/images/logo.svg" alt="" width="96" height="96">

# Lantern

**Self-hosted personal finance: budgeting, portfolio analysis, forecasting and more.**
Net worth, transactions, budgets, investments, rental properties and cash-flow
forecasts, on a server you control.

[![CI](https://github.com/samteplov/lantern-finance/actions/workflows/ci.yml/badge.svg)](https://github.com/samteplov/lantern-finance/actions/workflows/ci.yml)
[![Release](https://img.shields.io/github/v/tag/samteplov/lantern-finance?sort=semver&label=release)](CHANGELOG.md)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)
![Python 3.12](https://img.shields.io/badge/python-3.12-3776AB?logo=python&logoColor=white)
![PostgreSQL 16](https://img.shields.io/badge/postgres-16-4169E1?logo=postgresql&logoColor=white)
![Docker Compose](https://img.shields.io/badge/docker-compose-2496ED?logo=docker&logoColor=white)

[Quick start](#quick-start) · [Deploy](docs/deploy/README.md) · [User guide](docs/user-guide.md) · [Docs](docs/README.md) · [Changelog](CHANGELOG.md)

<img src="docs/images/dashboard.png" alt="The dashboard: net worth, assets, liabilities, real-estate equity, market changes and asset allocation" width="900">

</div>

## Features

- **Net worth over time** across bank, card, loan, investment and real-estate accounts
- **Automatic bank sync** through [SimpleFIN Bridge](https://beta-bridge.simplefin.org/), plus manual accounts and transactions
- **Transactions** with rule-based categorization, subcategories, search, notes, bulk edits and CSV export
- **Reports:** monthly summary, cash-flow Sankey, month-by-month comparison and annual report. Every total opens the transactions behind it
- **Budgets** per category, and **payment reminders** for cards and loans
- **Investments:** holdings priced from Yahoo Finance and the TSP, performance, contributions and employer match
- **Rental properties:** income and expenses by tax category, PDF receipts, value history and equity
- **Forecasts:** day-by-day cash projection from recurring income and bills, and a long-range net-worth plan
- **Military vs civilian career** comparison with DFAS pay tables and editable assumptions
- **Runs on your hardware:** HTTPS, nightly jobs, backups with a weekly restore check, a one-command deploy with rollback, monitoring, and a full data export. No telemetry, and no outside JavaScript or fonts

<table>
  <tr>
    <td><img src="docs/images/reports.png" alt="Reports: monthly summary, spending by category and the cash-flow Sankey"></td>
    <td><img src="docs/images/transactions.png" alt="Transactions with filters and quick filters"></td>
  </tr>
  <tr>
    <td><img src="docs/images/investments.png" alt="Investments: portfolio value and performance over time"></td>
    <td><img src="docs/images/properties.png" alt="Real estate: rental income, expenses and equity"></td>
  </tr>
  <tr>
    <td><img src="docs/images/forecast.png" alt="Cash-flow forecast for the next 90 days"></td>
    <td><img src="docs/images/plan.png" alt="Long-range net-worth plan"></td>
  </tr>
</table>

<sub>Screenshots use made-up demo data (`scripts/seed_demo.py`).</sub>

## Quick start

You need Docker with the Compose plugin, `git` and `python3`.

```bash
git clone https://github.com/samteplov/lantern-finance.git
cd lantern-finance
cp .env.example .env
```

Edit `.env` and replace the example values. `APP_HOST` is the name or IP you'll
type in the browser:

```env
APP_HOST=localhost
SECRET_KEY=replace-with-a-long-random-string
ENCRYPTION_KEY=replace-with-a-fernet-key
AUTH_USERNAME=admin
AUTH_PASSWORD=replace-with-a-strong-password
```

```bash
python3 -c "import secrets; print(secrets.token_urlsafe(48))"                           # SECRET_KEY
python3 -c "import base64, os; print(base64.urlsafe_b64encode(os.urandom(32)).decode())"  # ENCRYPTION_KEY
python3 scripts/hash_password.py                                                          # AUTH_PASSWORD (hashed)
```

The app refuses to start with the example `SECRET_KEY` or `AUTH_PASSWORD`. Then:

```bash
python3 scripts/setup_dozzle_auth.py --username admin   # login for the log viewer
docker compose up -d --build
```

Open **https://localhost**, accept the certificate warning once (Caddy made its
own certificate), and sign in. To look around before connecting a bank, load a
year of made-up data with `docker compose run --rm app python scripts/seed_demo.py`.

Then follow the [first-time setup](docs/user-guide.md#first-time-setup).

## Deploy

| Where | Guide |
|---|---|
| Your computer | [local](docs/deploy/local.md) |
| **Home server** (recommended) | [home server](docs/deploy/home-server.md) |
| Cloud VPS: AWS Lightsail/EC2, DigitalOcean, Hetzner, Azure VM | [vps](docs/deploy/vps.md) |
| Fly.io · Render · Railway · Azure Container Apps | [fly](docs/deploy/fly.md) · [render](docs/deploy/render.md) · [railway](docs/deploy/railway.md) · [azure](docs/deploy/azure-container-apps.md) |
| Supabase as the database | [supabase](docs/deploy/supabase.md) |

Lantern is built for a private network. Before exposing it to the
internet, read [Putting it on the internet](docs/deploy/internet-exposure.md).

## Versions and updates

Releases are tagged `vX.Y.Z` ([semantic versioning](https://semver.org/)), and
every change is listed in the [changelog](CHANGELOG.md). Settings → About shows
the running version. On a Compose install, `scripts/deploy.sh` checks out the
newest release, backs up the database, builds the new version while the site
stays up, migrates, switches over, and keeps the last three versions for rollback
([operations](docs/operations.md#deploying-an-update)).

## Documentation

| | |
|---|---|
| [User guide](docs/user-guide.md) | Pages and first-time setup |
| [What the totals mean](docs/metrics.md) | How every number is calculated |
| [Configuration](docs/configuration.md) | Every environment variable |
| [Operations](docs/operations.md) | Deploys, rollback, backups, monitoring, troubleshooting |
| [Architecture](docs/architecture.md) | How it fits together, with diagrams |
| [Database](docs/database.md) | Tables and the entity-relationship diagram |
| [Development](docs/development.md) | Run from source, tests, migrations |
| [Contributing](CONTRIBUTING.md) | The rules every change follows |

## Built with

[FastAPI](https://fastapi.tiangolo.com/) · [Jinja2](https://jinja.palletsprojects.com/) ·
[HTMX](https://htmx.org/) · [SQLAlchemy 2](https://www.sqlalchemy.org/) (async) ·
[PostgreSQL](https://www.postgresql.org/) · [Alembic](https://alembic.sqlalchemy.org/) ·
[Celery](https://docs.celeryq.dev/) + [Redis](https://redis.io/) ·
[Tailwind CSS](https://tailwindcss.com/) + [DaisyUI](https://daisyui.com/) ·
[Chart.js](https://www.chartjs.org/) · [Caddy](https://caddyserver.com/)

## The name

Diogenes is said to have walked through Athens in broad daylight with a lit
lantern, looking for an honest man. This one looks for honest numbers.

## License

[MIT](LICENSE)
