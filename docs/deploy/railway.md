# Railway

> **Untested end to end.** This follows Railway's documentation as of December
> 2026. Please report what you had to change.

Two services built from your fork (web and worker) plus Railway's Postgres and
Redis templates, in one project. Read
[Putting it on the internet](internet-exposure.md) first.

**Cost.** Usage-based. The Hobby plan ($5/month, including $5 of usage) covers a
small install. Expect $5–20 a month depending on memory.

## 1. Project and databases

1. Fork the repository on GitHub.
2. In Railway: **New Project → Deploy from GitHub repo**, and pick your fork.
   This first service will be the web service. Rename it `web`.
3. In the project, **+ Create → Database → PostgreSQL**, then
   **+ Create → Database → Redis**.

## 2. The web service

Railway builds the `Dockerfile` it finds. In the `web` service's **Settings**:

- **Deploy → Pre-deploy command:** `alembic upgrade head`
- **Deploy → Healthcheck path:** `/health`
- **Networking → Generate Domain**

In its **Variables**:

```text
DATABASE_URL=${{Postgres.DATABASE_URL}}
REDIS_URL=${{Redis.REDIS_URL}}
SECRET_KEY=replace-with-a-long-random-string
ENCRYPTION_KEY=replace-with-a-fernet-key
AUTH_USERNAME=admin
AUTH_PASSWORD=replace-with-a-strong-password
PUBLIC_HOSTS=${{RAILWAY_PUBLIC_DOMAIN}}
```

Replace the example values: generate the secrets as in
[the overview](README.md#what-every-deployment-needs), and set
`AUTH_PASSWORD` to the `Hash:` line from `python3 scripts/hash_password.py`, with
single `$` signs. Railway's proxy reports the public name in `X-Forwarded-Host`,
so `PUBLIC_HOSTS` tells the cross-site check which name to expect. Add any
custom domain to it, comma-separated.

`DATABASE_URL` comes as `postgresql://...` on Railway's private network, and
the app rewrites it for asyncpg.

## 3. The worker service

**+ Create → GitHub Repo**, and pick the same fork. Name it `worker`. In its
settings:

- **Deploy → Custom start command:** `celery -A tasks worker -B --loglevel=info`
- **Replicas:** 1. It also runs the scheduler, so never more.
- No domain, no pre-deploy command

Give it the same variables. Railway's **shared variables** save typing them
twice.

## Updating

Both services redeploy on every push to the watched branch. The web service
migrates first, in its pre-deploy step, but the worker may start a moment
earlier. If a release adds a migration and the worker logs database errors
right after the deploy, restart the worker. To deploy only releases, have both
services watch a branch you move to each new tag, or turn off automatic deploys.

## Backups

Check the Postgres service's **Backups** tab (available on paid plans). Also
download Settings → **Export Everything** now and then.
