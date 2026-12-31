# Fly.io

> **Untested end to end.** This follows Fly.io's documentation as of December
> 2026. Please report what you had to change.

The image runs as two process groups, `web` and `worker`, with Fly Managed
Postgres and Upstash Redis. Migrations run as the release command on every
deploy. Read [Putting it on the internet](internet-exposure.md) first.

## 1. Create the app

Install [flyctl](https://fly.io/docs/flyctl/install/), then `fly auth login`.
From the repo, at the latest release tag (`git tag` lists them):

```bash
git checkout v0.3.1
fly launch --no-deploy --name my-finance --region iad   # say no to its database offers
```

Replace the generated `fly.toml` with:

```toml
app = "my-finance"
primary_region = "iad"

[build]
  dockerfile = "Dockerfile"

[deploy]
  release_command = "alembic upgrade head"

[processes]
  web = "uvicorn app.main:app --host 0.0.0.0 --port 8000 --proxy-headers --forwarded-allow-ips *"
  worker = "celery -A tasks worker -B --loglevel=info"

[http_service]
  processes = ["web"]
  internal_port = 8000
  force_https = true
  auto_stop_machines = "stop"     # "off" keeps it always warm (costs more)
  auto_start_machines = true
  min_machines_running = 0

  [[http_service.checks]]
    path = "/health"
    interval = "30s"
    timeout = "5s"

[[vm]]
  processes = ["web", "worker"]
  size = "shared-cpu-1x"
  memory = "512mb"                # raise to 1gb if the worker runs out of memory
```

The worker has no service, so Fly never stops it, and its scheduler keeps
running.

## 2. Database and Redis

```bash
fly mpg create --name my-finance-db --region iad --pg-major-version 16
fly mpg attach <cluster-id> -a my-finance     # sets DATABASE_URL
fly redis create                              # Upstash; note the private redis:// URL
```

The attached `DATABASE_URL` is a `postgres://` URL through PgBouncer in session
mode, which works as given. The app rewrites it for asyncpg.

Upstash pay-as-you-go charges per command, and a Celery worker polls Redis
constantly, so a fixed-price Upstash plan may cost less. Check the usage page
after a day.

## 3. Secrets

Generate the values as in [the overview](README.md#what-every-deployment-needs).
For `AUTH_PASSWORD`, use the `Hash:` line from `scripts/hash_password.py`, with
single `$` signs, inside single quotes:

```bash
fly secrets set --stage \
  REDIS_URL='redis://default:...@fly-my-finance-redis.upstash.io:6379' \
  SECRET_KEY='...' ENCRYPTION_KEY='...' \
  AUTH_USERNAME='admin' AUTH_PASSWORD='pbkdf2_sha256$600000$...'
```

## 4. Deploy

```bash
fly deploy --ha=false            # one machine per process group
fly scale count worker=1 web=1   # make sure: exactly one worker
fly open
```

**Exactly one worker.** Without `--ha=false`, Fly creates two machines per
process group, and two workers would run every scheduled job twice. Check with
`fly status`.

If a form fails with "Forbidden: cross-origin request blocked", run
`fly secrets set PUBLIC_HOSTS=my-finance.fly.dev` (plus any custom domain).

## Updating

```bash
git fetch --tags && git checkout v0.3.1
fly deploy
```

The release command migrates before any machine is updated. If it fails, the
deploy stops and the old version keeps running.

## Backups

Managed Postgres takes automatic backups. See `fly mpg` for restores. Also
download Settings → **Export Everything** now and then.
