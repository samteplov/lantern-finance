# Development

How to run Lantern from source, run the tests and change the code. The
rules a change has to follow are in [CONTRIBUTING.md](../CONTRIBUTING.md), and
how the code fits together is in [architecture.md](architecture.md).

## What you need

- Docker with the Compose plugin
- Python **3.12** for running the tests on your machine. The pinned numpy 1.26
  doesn't install on newer Pythons. Without 3.12, run the tests in Docker
  ([below](#tests)).
- Node.js 20+ for the JavaScript tests and for rebuilding the CSS/JS bundle

## Run it locally

```bash
git clone https://github.com/samteplov/lantern-finance.git
cd lantern-finance
cp .env.example .env          # then set the values below
python3 scripts/setup_dozzle_auth.py --username admin   # Dozzle won't start without it
docker compose -f docker-compose.yml -f docker-compose.dev.yml up -d --build
```

In `.env`, set `APP_HOST=localhost` and a real `SECRET_KEY`, `ENCRYPTION_KEY`
and `AUTH_PASSWORD` ([configuration](configuration.md); the app refuses to start
with the example values). Then open <https://localhost> and accept the
certificate warning once, or trust Caddy's CA
([how](deploy/home-server.md#trust-the-certificate)).

`docker-compose.dev.yml` mounts `./app` and `./tasks` into the containers and
starts Uvicorn with `--reload`, so a saved Python file or template shows up on
the next request. Celery doesn't reload: after changing worker code, run
`docker compose -f docker-compose.yml -f docker-compose.dev.yml restart worker`.
Never copy the dev file to `docker-compose.override.yml`, which Compose would
load everywhere, production included.

### Demo data

An empty database makes most pages blank. Fill it with a year of made-up
accounts, transactions, holdings, a rental property and budgets:

```bash
docker compose run --rm app python scripts/seed_demo.py
```

It refuses to run on a database that already has accounts. The README
screenshots come from this data.

## Tests

```bash
pip install -r requirements.txt pytest pytest-asyncio aiosqlite
pytest                                   # SQLite: fast, no setup
pytest tests/test_sync.py::test_name -q  # one test
node --test tests/*.test.cjs             # JavaScript
```

Without Python 3.12 on your machine:

```bash
docker run --rm -v "$PWD":/work -w /work python:3.12-slim bash -c \
  "apt-get update -qq && apt-get install -y -qq gcc libpq-dev >/dev/null && pip install -q -r requirements.txt pytest pytest-asyncio aiosqlite && pytest -q"
```

`tests/conftest.py` ignores `.env` and makes up an `ENCRYPTION_KEY`, so the
tests never touch real credentials or a real database. The run should be
warning-free.

**Against real Postgres.** Some behaviour (constraints, `date_trunc` pages, the
migration chain) only shows on Postgres. Point `TEST_DATABASE_URL` at a scratch
database; each test makes and drops its own schema:

```bash
docker run -d --name ft-test-pg -e POSTGRES_USER=t -e POSTGRES_PASSWORD=t -e POSTGRES_DB=scratch -p 5433:5432 postgres:16-alpine
TEST_DATABASE_URL=postgresql+asyncpg://t:t@localhost:5433/scratch pytest
```

**The two safety nets.**

- `tests/test_page_smoke.py` signs in to the real app and loads every GET page
  and partial against `tests/seed_data.py`, a database with one of everything.
  A new GET route fails `test_every_get_route_is_covered` until it's in `PAGES`
  (or in `EXEMPT`, with a reason).
- `tests/test_totals_characterization.py` freezes the clock and compares the
  totals on the dashboard, reports, annual report and investments pages with
  `tests/golden/totals.json`. When a change moves a total on purpose,
  regenerate the file on Postgres and review the diff:

  ```bash
  UPDATE_GOLDEN=1 TEST_DATABASE_URL=postgresql+asyncpg://t:t@localhost:5433/scratch \
    pytest tests/test_totals_characterization.py
  git diff tests/golden/totals.json
  ```

**CI** (GitHub Actions, every pull request and push to `main`) runs ruff for
syntax errors and undefined names, checks the migrations have one head and
survive upgrade → downgrade → upgrade, runs pytest against Postgres 16, runs
the JS tests, checks the built assets are committed, and runs `pip-audit`
(findings appear in the job summary).

## Database migrations

Migrations are numbered `alembic/versions/NNN_description.py`. Continue the
numbering and hand-edit the generated file:

```bash
# The -v mount keeps the new file: the image's alembic/ is a copy.
docker compose run --rm -v "$PWD/alembic:/app/alembic" app alembic revision -m "add widgets table"
docker compose run --rm -v "$PWD/alembic:/app/alembic" app alembic upgrade head
```

A migration must preserve data and have a working `downgrade()`
([the rules](../CONTRIBUTING.md#rules-for-every-change)). After changing a
model, regenerate the diagram in [database.md](database.md) (a test fails
until you do):

```bash
python scripts/gen_erd.py        # with the test requirements installed (Python 3.12)
```

## Front-end assets

Tailwind, DaisyUI, HTMX and Chart.js are built into `app/static/vendor` and
committed, because servers have no Node.js or CDN access. Rebuild after adding
Tailwind classes to a template or changing a JS dependency, and commit the
result:

```bash
npm ci --ignore-scripts
npm run build:assets
```

Pinned versions and integrity hashes are in `package.json` and
`package-lock.json`, and the build writes checksums and third-party licenses
into `app/static/vendor`. If CI's vendor check fails, rebuild and commit the
assets.

Page JavaScript lives in `app/static/js/`; each file there has a
`tests/*.test.cjs` test. Link static files with `{{ static_url('js/x.js') }}`,
which adds a cache-busting hash.

## Dependencies

`requirements.in` is the list people edit, and `requirements.txt` is the
pinned lockfile generated from it. Don't edit `requirements.txt` by hand.
`pyproject.toml` repeats `requirements.in`, and a test keeps the two equal.

```bash
docker run --rm -v "$PWD":/work -w /work python:3.12-slim bash -c \
  "apt-get update -qq && apt-get install -y -qq gcc libpq-dev >/dev/null && pip install -q pip-tools && pip-compile --no-emit-index-url --output-file=requirements.txt requirements.in"
```

To bump one package (for example after a `pip-audit` finding) and keep every
other pin, add `--upgrade-package <name>`. Don't pass `--no-index`.

## Releases

Versions follow [semantic versioning](https://semver.org/). `CHANGELOG.md` keeps
an `[Unreleased]` section. A release dates it, bumps the version in
`pyproject.toml`, `app/version.py` and the README's release badge (tests keep
them equal), and is tagged
`vX.Y.Z` on `main` ([operations](operations.md#deploying-an-update) covers deploying).
