# Operations

Running Lantern day to day on a server with Docker Compose: deploys,
rollback, backups, monitoring, restores and troubleshooting. Setting up a new
server is in [the deploy guides](deploy/README.md); configuration is in
[configuration.md](configuration.md).

Commands run from the repo folder on the server. If Docker on your server
requires root, put `sudo` in front of each `docker` command.

- [Common commands](#common-commands)
- [Deploying an update](#deploying-an-update) and [rollback](#rollback)
- [Backups](#backups), [restore](#restore-database-from-backup), [moving to another machine](#import-existing-data-from-another-machine)
- [Boot resilience](#boot-resilience) and [other volumes](#backing-up-non-database-volumes)
- [Monitoring](#monitoring)
- [Troubleshooting](#troubleshooting)
- [Security checklist](#security-checklist-recommended) and [dependencies](#dependencies)

## Common Commands

Start services:

```bash
docker compose up -d
```

Rebuild after code changes (on a fresh install or for development; production
deploys use `scripts/deploy.sh`, below, which tags each version for rollback):

```bash
docker compose up -d --build
```

Develop with live reload (mounts `./app` and `./tasks`, restarts uvicorn on
change; restart the worker yourself after changing task code):

```bash
docker compose -f docker-compose.yml -f docker-compose.dev.yml up -d --build
```

View logs:

```bash
docker compose logs -f app worker
```

Stop services:

```bash
docker compose down
```

Check running containers:

```bash
docker compose ps
```

## Deploying an update

This is for an install from [the home-server guide](deploy/home-server.md) or
[a VPS](deploy/vps.md): Docker Compose on a machine you manage. Run the deploy
script from the repo folder on the server:

```bash
scripts/deploy.sh                # the newest release tag; shows the new commits and asks first
scripts/deploy.sh v0.3.0         # a specific release
scripts/deploy.sh --dry-run      # list the steps and commands without running them
scripts/deploy.sh --yes          # don't ask (for example over a non-interactive SSH command)
scripts/deploy.sh --branch main  # the tip of a branch instead (git checkout main first)
```

**Releases.** Servers deploy release tags (`vX.Y.Z`, listed in the
[changelog](../CHANGELOG.md)). The script fetches tags and checks the release out
detached, so `git status` on the server says "HEAD detached at v0.3.0"; that's
expected. It refuses a tag older than what's checked out: going back is a
[rollback](#rollback), which needs a database downgrade first.

It runs the steps below one at a time and prints each command and whether it
PASSED or FAILED. The first failure stops it with a note on the state the server
is in (for example "the app and worker are STOPPED, so the site is down") and
what to do next. Every step can be repeated, so after fixing the cause, run it
again. Before changing anything it checks that there are no uncommitted changes
to tracked files, that the release isn't older than what's checked out (or, with
`--branch`, that you're on that branch and it can fast-forward), that `db` is running, that `secrets/dozzle/users.yml` exists, and that `/` has at
least `DEPLOY_MIN_FREE_GB` (default 5) GB free. It saves the database to
`backups/predeploy_<timestamp>.sql` and checks the dump is complete before
building, and at the end checks that every service is running, the database is
at the newest migration, and the app is running the new build. A copy of the
output goes to `logs/deploy_<timestamp>.log`.

**How versions work.** The code is baked into one Docker image per version,
`finance-tracker:<version>`, shared by `migrate`, `app` and `worker`. (The
image, the boot unit and the backup files keep the name `finance-tracker` from
before the app was called Lantern: renaming them would break existing servers.) The version
is `git describe --tags --always`: `v0.3.0` on a tag, `v0.3.0-3-gabc1234` three
commits later. `finance-tracker:current` marks the deployed one, and Compose
(and the boot unit, after a reboot) always start `current`. A `git pull` alone
changes nothing that's running. The site stays up while the new image builds
and is down only while the database migrates and the containers restart.
Settings → About shows the running build. The script keeps the newest
`DEPLOY_KEEP_IMAGES` (default 3) versions for rollback and removes older
`finance-tracker` images (never other images, never volumes). An older version
can always be rebuilt from its git tag: dependencies are pinned.

`DEPLOY_SETTLE_SECONDS` (default 15) sets how long it waits before checking the
services stayed up; `DEPLOY_BRANCH`, when set, deploys that branch like `--branch`.
It doesn't recreate Caddy: after a Caddyfile change, also run
`docker compose up -d --force-recreate caddy`.

The same steps by hand:

```bash
git fetch --tags origin
git checkout --detach v0.3.0                  # the release; or: git pull --ff-only (a branch)
VERSION=$(git describe --tags --always)       # v0.3.0

# Back up first. The single quotes make $POSTGRES_USER/$POSTGRES_DB expand inside
# the db container; unquoted, the host shell expands them (usually to nothing).
# umask 077: the dump is readable by you only.
mkdir -p backups
(umask 077; docker compose exec -T db sh -c 'pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB"' > backups/predeploy_$(date +%F_%H%M%S).sql)

# Build the new image (the site keeps running)
APP_VERSION=$VERSION docker compose build migrate

# Stop, migrate with the new image, make it current, start
docker compose stop -t 120 app worker
APP_VERSION=$VERSION docker compose run --rm migrate alembic upgrade head
docker tag finance-tracker:$VERSION finance-tracker:current
docker compose up -d db redis app worker caddy docker-socket-proxy uptime-kuma dozzle

# Verify
docker compose ps                              # app/worker "Up", migrate "Exited (0)"
docker compose run --rm app alembic current    # should match the newest file in alembic/versions/
docker compose exec -T app printenv APP_BUILD  # should be $VERSION
docker images finance-tracker                  # the kept versions
```

The first deploy of this setup, from a version whose containers still mount
`./app`: run `scripts/deploy.sh` without pulling first. The copy on the server
then is the old script, which stops `app` and `worker` before it pulls. (The new
script also stops containers it finds mounting `./app` before pulling, but if
you pull by hand first, the old containers run the new code until then.)

### Rollback

To go back to the previous version after a deploy (`docker images finance-tracker`
lists the versions kept; the script prints the previous one as "was ..."):

1. If the deploy ran a new migration, downgrade first, while `current` is still
   the **new** image (the old image doesn't contain the newer migration, so it
   can't undo it): `docker compose run --rm migrate alembic downgrade <previous revision>`.
   If the deploy stopped before making the new image current, name it:
   `APP_VERSION=<new version> docker compose run --rm migrate alembic downgrade <previous revision>`.
   The deploy script prints the exact command and the revision it started from.
2. Point `current` at the previous version and start it:
   `docker tag finance-tracker:<previous version> finance-tracker:current`, then
   `docker compose up -d db redis app worker caddy docker-socket-proxy uptime-kuma dozzle`.
3. `git checkout <previous commit or tag>`, so `docker-compose.yml`, the Caddyfile
   and the scripts match the running version. Careful: the next
   `scripts/deploy.sh` with no tag deploys the newest release again, the one you
   just backed out of; name the fixed release when there is one. After rolling
   back to a version from before v0.2.0, `git checkout main` before the next
   deploy: that version's script deploys `main`, not tags.
4. If data needs restoring, the dump from before the deploy is in `backups/predeploy_*.sql`.

If the previous version's image was already removed, rebuild it from its tag:
`git checkout <tag>`, then `APP_VERSION=<tag> docker compose build migrate`, and
continue from step 2. If the image that was current had no version tag (built
by `docker compose up -d --build`), the script tagged it `pre-<commit>` before
switching; `docker images finance-tracker` shows it.

**Back to a version from before this image setup** (its `docker-compose.yml`
builds three images, `finance-tracker-migrate`/`-app`/`-worker`, and mounts the
code): downgrade first as in step 1, then `git checkout <that commit>` and
`docker compose up -d --build db redis app worker caddy docker-socket-proxy uptime-kuma dozzle`.
The deploy script leaves those three images in place; once you're happy with
the new version, remove them with
`docker rmi finance-tracker-migrate finance-tracker-app finance-tracker-worker`.

### Moving a server to the public repository

Lantern's public repository (`samteplov/lantern-finance`) starts with v0.3.0
and doesn't share history with the private `finance-tracker` repository it
came from. A server installed from the old repository moves over once, by
hand; after that, `scripts/deploy.sh` deploys new tags as usual. Run this in
the existing folder (for example `~/finance-tracker`), on v0.3.0 already
deployed from the old repository, so nothing restarts:

```bash
cd ~/finance-tracker
git remote set-url origin https://github.com/samteplov/lantern-finance.git
git fetch --tags --force origin
git checkout --detach v0.3.0      # the same files as the deployed v0.3.0
git describe --tags --always      # v0.3.0
```

- **Keep the folder and its name.** Compose names the volumes after the
  folder (`finance-tracker_postgres_data`, `finance-tracker_caddy_data`, …).
  A fresh clone into `~/lantern-finance` would start on new, empty volumes: an
  empty app and a new HTTPS certificate authority every device must trust
  again. The data would still be in the old volumes, but the site would look
  empty. If you must use another folder, set `COMPOSE_PROJECT_NAME=finance-tracker`
  in its `.env`.
- `scripts/deploy.sh` won't do this step: it refuses a tag that isn't a
  successor of what's checked out, and the new history isn't.
- Until the remote is changed, `scripts/deploy.sh` fetches from the old
  repository and finds no newer releases, so it keeps offering v0.3.0.

## Backups

This repo includes backup scripts:
- `scripts/backup_db.sh`
- `scripts/install_db_backup_cron.sh`

Install daily backup cron (7 daily + 4 weekly retained):

```bash
chmod +x scripts/backup_db.sh scripts/install_db_backup_cron.sh
./scripts/install_db_backup_cron.sh
```

Default schedule is daily at `02:15` server time.

Backup locations:
- `backups/postgres/daily`
- `backups/postgres/weekly`

Each dump is written to a temporary `.partial` file and kept only if it is valid
gzip, at least `MIN_BACKUP_BYTES` (default 1024), and ends with pg_dump's
`-- PostgreSQL database dump complete` marker. A failed run logs an `ERROR:` line
and exits non-zero without touching existing backups, so it can't push good dumps
out of the retention window. Check recent runs with:

```bash
tail -20 logs/db_backup.log
```

**Restore check.** A backup isn't known to be good until it has been restored.
`scripts/verify_backup.sh` restores the newest daily dump into a throwaway
Postgres container (no network, removed afterwards) and checks that it restores
without errors, has a migration revision, and that `accounts` and `transactions`
have rows. It warns when the dump grew more than 50% since the last check or is
over 500 MB, and prints how much of the database is receipt PDFs. The cron
installer also schedules it weekly (Sunday 03:45, logging to
`logs/backup_verify.log`); run it by hand any time, or on a specific dump:

```bash
bash scripts/verify_backup.sh                      # the newest daily dump
bash scripts/verify_backup.sh backups/postgres/weekly/finance_tracker_2026-W52.sql.gz
tail -20 logs/backup_verify.log
```

These backups live on the same disk as the database. Copy them somewhere else
too (another machine, a USB drive, cloud storage) so a disk failure doesn't take
both.

**Export everything.** Settings → **Export Everything (ZIP)** downloads every
table as JSON (exact amounts) and CSV, the receipt PDFs as files, and a
`manifest.json` with the app version, migration revision and row counts. It
leaves out the stored SimpleFIN credential. It's a readable copy of your data,
not a replacement for the `pg_dump` backups (restore from those).

## Boot Resilience

`restart: unless-stopped` on each service only handles mid-session crash recovery. On a host reboot, the Docker daemon relaunches containers directly as it starts, bypassing `depends_on` — so `app`/`worker` can start before `db` is ready. Install a systemd unit that re-runs `docker compose up -d` once Docker is up, so `depends_on` ordering gets re-applied:

```bash
sudo bash scripts/install_boot_unit.sh
```

It auto-detects whether Docker is installed via snap (`snap.docker.dockerd.service`) or docker-ce (`docker.service`) and wires the dependency accordingly. Verify with:

```bash
systemctl status finance-tracker.service
systemctl is-enabled finance-tracker.service
```

Test it for real with an actual reboot, then confirm `docker compose ps -a` shows no exited `app`/`worker`/`db` and the logs have no DNS/connection errors from the boot.

## Backing Up Non-Database Volumes

`scripts/backup_db.sh` covers Postgres. Two other named volumes hold state that has no other backup: Caddy's self-signed CA/certs (`caddy_data`, `caddy_config`) and Uptime Kuma's config/monitors (`uptime_kuma_data`). Useful before any operation that could wipe them (e.g. migrating to a different Docker install):

```bash
bash scripts/backup_docker_volumes.sh
# prints a timestamp directory under backups/docker_volumes/

bash scripts/restore_docker_volumes.sh <timestamp>
```

Restore must run after the target volumes exist but before `caddy`/`uptime-kuma` start for the first time (e.g. right after `docker compose up --no-start`) — otherwise those containers generate fresh state (a new CA, an empty config) before the restore gets a chance to populate it.

## Monitoring

Both dashboards are available directly in your LAN browser through Caddy HTTPS:

- **Uptime Kuma** — `https://<your-hostname>:3001`. Use your existing Kuma login;
  on a fresh installation, create the admin account. Existing monitors, accounts,
  and settings stay in `uptime_kuma_data`. Keep Kuma's built-in authentication
  enabled. For an HTTP(s) monitor of `https://<your-hostname>/health`, configure
  trust for Caddy's internal CA (or the monitor's self-signed-certificate option).
- **Dozzle** — `https://<your-hostname>:8081`. Sign in with the username and password
  created by `scripts/setup_dozzle_auth.py`. The generated account can view logs;
  container actions, shell access, and administrative roles are disabled. Dozzle's
  registry image-update check is disabled because the image is pinned; update it
  by changing the Compose tag and pulling the image explicitly.

Use **HTTPS**, not the old HTTP URLs. Both reuse Caddy's existing internal CA;
trust its root certificate on each device as described in
[the home-server guide](deploy/home-server.md#trust-the-certificate). No SSH
tunnel is needed. Only Caddy publishes these ports, so there is no direct HTTP
route to the dashboards from the LAN. Do not forward them through your router.

Both services use the restricted `docker-socket-proxy`. In Kuma, add a Docker
Host with connection type **TCP** and URL `tcp://docker-socket-proxy:2375`, then
create Docker Container monitors using it. The proxy permits inspection/logs,
not container start/stop/exec actions.

To rotate Dozzle's password, run `python3 scripts/setup_dozzle_auth.py --username admin --replace`,
then recreate Dozzle: `docker compose up -d --no-deps --force-recreate dozzle`.
The helper replaces the single-user file; it does not merge additional users.
Back up `secrets/dozzle/users.yml` securely along with the existing server secrets.
Dozzle's UI preferences are stored separately in `dozzle_data`.

**Background jobs.** `https://<your-hostname>/health/jobs` (public, like
`/health`) returns 200 when every job has succeeded recently and 503 when one
hasn't: the scheduler's 15-minute check within an hour, the bank sync within
twice its interval (at most 48 hours), and price refresh and the net-worth
snapshot within 48 hours. It shows ages only, never error text; the details are
on Settings → **System status**. In Uptime Kuma, add an HTTP(s) monitor for
`/health/jobs` (accepted status codes 200-299, the same certificate setting as
`/health`) to be told when the nightly jobs stop. A fresh install reports 503
until the first daily run.

**Timing logs.** Each request and each outside call (Yahoo, TSP, SimpleFIN,
Zillow/Redfin) logs one line to the `app.timing` logger, such as
`request GET /reports/ 200 84.2ms` or `external tsp.csv 412.0ms ok`; requests
over 1 s and outside calls over 3 s are warnings. Filter Dozzle on `app.timing`
to find slow pages. These lines leave out query strings (search terms);
uvicorn's own access log, also in Dozzle, still includes them.

See [monitoring HTTPS deployment](monitoring-https.md) for upgrading an
existing installation without changing your finance data or Kuma settings.

## Restore Database from Backup

The commands run `psql`/`pg_restore` **inside** the `db` container, so the single
quotes matter: they make `$POSTGRES_USER` and `$POSTGRES_DB` expand there, not in
your shell (where they're usually unset).

The nightly backups and the pre-deploy dumps are plain SQL made without
`--clean`, so restore them into an **empty** database. This replaces everything
in the database with the backup:

```bash
docker compose stop app worker
docker compose up -d db
# Empty the database (DESTRUCTIVE: make sure the backup file is good first,
# e.g. bash scripts/verify_backup.sh <file>)
docker compose exec -T db sh -c 'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -c "DROP SCHEMA public CASCADE; CREATE SCHEMA public;"'

# A nightly backup (.sql.gz):
gunzip -c backups/postgres/daily/<file>.sql.gz | docker compose exec -T db sh -c 'psql -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB"'
# or a pre-deploy dump (.sql):
docker compose exec -T db sh -c 'psql -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB"' < backups/predeploy_<timestamp>.sql

docker compose up -d app worker
```

A custom-format dump (`.dump`, from `pg_dump -Fc`) can restore over an existing
database:

```bash
docker compose exec -T db sh -c 'pg_restore -U "$POSTGRES_USER" -d "$POSTGRES_DB" --clean --if-exists' < /path/to/backup.dump
```

## Import Existing Data from Another Machine

Create a dump on the source machine:

```bash
docker compose exec -T db sh -c 'pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" -Fc' > finance_tracker.dump
```

Copy it to the server:

```bash
scp finance_tracker.dump <user>@<server>:/home/<user>/
```

Restore it on the server, with `app` and `worker` stopped:

```bash
docker compose stop app worker
docker compose exec -T db sh -c 'pg_restore -U "$POSTGRES_USER" -d "$POSTGRES_DB" --clean --if-exists' < /home/<user>/finance_tracker.dump
docker compose up -d app worker
```

Copy the source's `ENCRYPTION_KEY` into the new `.env` as well, or the
SimpleFIN connection has to be set up again.

## Troubleshooting

### App says column/table does not exist

Run migrations:

```bash
docker compose run --rm app alembic upgrade head
```

### Login does not work

Check `.env` values for:
- `AUTH_ENABLED`
- `AUTH_USERNAME`
- `AUTH_PASSWORD` (if hashed via `scripts/hash_password.py`, make sure you're typing the original plain-text password at the login form, not the hash)
- `SECRET_KEY`

After changes, restart app services:

```bash
docker compose up -d --build
```

### Warning about an unset variable when starting Docker

If Docker says a variable is not set, check your `.env` for accidental `$` characters.
If your password contains `$`, escape it as `$$` in `.env` for Docker Compose parsing.

### 500 error on page load

Check logs first:

```bash
docker compose logs --tail=200 app
```

Then confirm migrations were applied:

```bash
docker compose run --rm app alembic upgrade head
```

## Security Checklist (Recommended)

1. Keep `AUTH_ENABLED=true` (the default). The app refuses to boot if `AUTH_ENABLED=true` and `AUTH_PASSWORD` is empty or still a placeholder (`admin` or an example value from these docs or `.env.example`).
2. Use a strong `AUTH_PASSWORD` and a random `SECRET_KEY` of 32+ characters (`python3 -c "import secrets; print(secrets.token_urlsafe(48))"`). An empty or placeholder `SECRET_KEY` refuses to boot; a short one logs a warning. Generate a hashed `AUTH_PASSWORD` with `python scripts/hash_password.py` instead of storing it in plain text. Changing `AUTH_PASSWORD`, `AUTH_USERNAME` or `SECRET_KEY` signs out every existing session; `SESSION_MAX_AGE_DAYS` (default 14) sets how long a login lasts.
3. Set a real `ENCRYPTION_KEY` (generate with `python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"`) — the app refuses to boot without one. It's used only to encrypt the stored SimpleFIN access URL, kept separate from `SECRET_KEY` so rotating one doesn't affect the other.
4. Keep this app on your private network (LAN or VPN) unless you have a reason not to. If it must be reachable from the internet, follow [Putting it on the internet](deploy/internet-exposure.md) first.
5. On a home server, don't forward Caddy's ports (`80`/`443`) through your router: `CADDY_TLS=internal` is a private CA meant for LAN/VPN access. For remote access, use a VPN such as Tailscale or WireGuard.
6. Do not commit `.env` or database dumps to Git.
7. Keep dashboard ports published only by Caddy, keep both dashboards' authentication enabled, and do not forward ports `3001` or `8081` through your router.
8. Check for dependency updates every 1-2 months. CI's `pip-audit` job fails when a pinned package has a known vulnerability, but it only runs on pull requests and pushes to `main`. Full regenerate: `docker run --rm -v "$PWD":/work -w /work python:3.12-slim bash -c "apt-get update -qq && apt-get install -y -qq gcc libpq-dev >/dev/null && pip install -q pip-tools && pip-compile --no-emit-index-url --output-file=requirements.txt requirements.in"`. To bump only specific packages (for example, to fix an audit finding) and keep every other pin, add `--upgrade-package <name>` once per package. Don't pass `--no-index`: current pip-tools forwards it to pip, which then can't reach PyPI. Review the diff, then rebuild and re-test before deploying.

## Dependencies

`requirements.txt` is a pinned lockfile, generated from `requirements.in` (the loose, human-edited source list) via `pip-compile` — see the security checklist for the exact command. To add or change a dependency, edit `requirements.in`, then regenerate `requirements.txt` the same way. Always rebuild and smoke-test (`docker compose up -d --build`, click through the main pages) after regenerating, since pinned versions can shift transitive deps (FastAPI/Pydantic/SQLAlchemy, etc.).
