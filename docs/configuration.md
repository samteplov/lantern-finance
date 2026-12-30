# Configuration

Lantern reads its settings from environment variables. With Docker
Compose they live in `.env` in the repo folder (start from `.env.example`). On a
hosting platform, enter them as the service's environment variables or secrets.

> **`$` in `.env`.** Docker Compose treats `$` as the start of a variable, so a
> value containing `$` (a `pbkdf2_sha256$...` password hash, a random key) is
> silently cut short. Write every `$` as `$$`. Hosting platforms don't need this.

## Required

| Variable | What it is |
|---|---|
| `DATABASE_URL` | PostgreSQL connection URL. `postgresql+asyncpg://user:pass@host:5432/db`. A platform's `postgres://` or `postgresql://` URL works as given: the app adds `+asyncpg`, and turns `?sslmode=require` into asyncpg's `?ssl=require`. |
| `REDIS_URL` | Redis URL for the background jobs and the login rate limit. `redis://host:6379/0`. A TLS URL (`rediss://`) needs `?ssl_cert_reqs=required` on the end. |
| `SECRET_KEY` | Signs the login cookie. 32+ random characters: `python3 -c "import secrets; print(secrets.token_urlsafe(48))"`. The app refuses to start when it's empty or an example value, and warns when it's shorter than 32 characters. Changing it signs everyone out. |
| `ENCRYPTION_KEY` | Encrypts the stored SimpleFIN bank credential. Generate with `python3 -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"`. The app refuses to start without it. **Changing it later makes the stored credential unreadable** (you'd reconnect SimpleFIN). Keep a copy somewhere safe. |
| `AUTH_PASSWORD` | The login password. Best stored as a hash from `python3 scripts/hash_password.py` (`pbkdf2_sha256$...`); plain text and `sha256:<hex>` also work. The app refuses to start when it's empty or an example value. |

## Optional

| Variable | Default | What it does |
|---|---|---|
| `AUTH_USERNAME` | `admin` | The login username. Changing it signs everyone out. |
| `AUTH_ENABLED` | `true` | Turns the login off when `false`. Only for a machine nobody else can reach. |
| `SESSION_MAX_AGE_DAYS` | `14` | How long a login lasts, 1–365 days. |
| `DAILY_JOBS_HOUR` | `4` | The daily jobs (bank sync, then prices, then the net-worth snapshot) run once a day at or after this hour (0–23), in the time zone chosen on the Settings page. |
| `SYNC_INTERVAL_HOURS` | `24` | Under 24 (e.g. `6`) adds a bank sync every that many hours, on top of the daily one. |
| `LOG_LEVEL` | `INFO` | Python log level for the app and the worker. |
| `PUBLIC_HOSTS` | empty | The host name(s) browsers use, comma-separated, for a hosting platform whose proxy doesn't pass the browser's `Host` header on. Symptom: every form or button answers "Forbidden: cross-origin request blocked". See [below](#public_hosts). |
| `PORT` | `8000` | The port the web process listens on inside its container. Platforms such as Render set it themselves. |

## Docker Compose only

These are read by `docker-compose.yml` and the Caddyfile, not by the app.

| Variable | Default | What it does |
|---|---|---|
| `APP_HOST` | `mini` | The host name or IP you type in the browser. Caddy serves the app on it and puts it in the certificate. A bare name or IP: no `https://`, port or path. |
| `CADDY_TLS` | `internal` | `internal`: Caddy's own certificate authority, which each device trusts once (for a LAN). An email address instead: a browser-trusted Let's Encrypt certificate, which needs `APP_HOST` to be a public domain whose ports 80 and 443 reach the machine. See [the VPS guide](deploy/vps.md). |
| `POSTGRES_USER`, `POSTGRES_PASSWORD`, `POSTGRES_DB` | – | Create the bundled Postgres database on first start. `DATABASE_URL` must use the same values with host `db`. |
| `APP_VERSION` | `current` | Which `finance-tracker:<version>` image Compose runs. `scripts/deploy.sh` sets it; leave it unset in `.env`. |

`scripts/deploy.sh` reads `DEPLOY_KEEP_IMAGES`, `DEPLOY_MIN_FREE_GB`,
`DEPLOY_SETTLE_SECONDS` and `DEPLOY_BRANCH` from the shell (see
[operations](operations.md#deploying-an-update)); the backup scripts read
`MIN_BACKUP_BYTES` and the retention settings at the top of each script.

## Settings in the app

Some settings are made on the **Settings** page and stored in the database,
not in the environment: the household time zone, the SimpleFIN connection, and
the forecast and plan inputs.

## PUBLIC_HOSTS

Every form post is checked against cross-site request forgery by comparing the
browser's `Origin` with the `Host` header the app receives. Behind Caddy, nginx
and most platforms the two match. A proxy that replaces `Host` with an internal
name makes every post fail with "Forbidden: cross-origin request blocked". Set
`PUBLIC_HOSTS` to the name in the browser's address bar, such as
`finance.example.com` or `myapp.up.railway.app` (with `:port` if the address
has one), and those posts are accepted.
Posts from any other site are still refused.
