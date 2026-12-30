# Render

> **Untested end to end.** This follows Render's documentation as of December
> 2026. Please report what you had to change.

A web service and a background worker built from the Dockerfile, a Render
Postgres database and a Key Value (Redis-compatible) instance, all described in
one blueprint. Read [Putting it on the internet](internet-exposure.md) first.

**Cost.** Background workers and the pre-deploy command (which runs migrations)
are only on paid plans. Free Postgres expires after 30 days. Plan on the
Starter tiers for everything, around $25–30 a month.

## 1. The blueprint

Fork the repository, and add `render.yaml` at the top of your fork:

```yaml
services:
  - type: web
    name: finance-web
    runtime: docker
    plan: starter
    dockerfilePath: ./Dockerfile
    preDeployCommand: alembic upgrade head
    healthCheckPath: /health
    envVars: &env
      - key: DATABASE_URL
        fromDatabase: { name: finance-db, property: connectionString }
      - key: REDIS_URL
        fromService: { type: keyvalue, name: finance-redis, property: connectionString }
      - key: SECRET_KEY
        sync: false
      - key: ENCRYPTION_KEY
        sync: false
      - key: AUTH_USERNAME
        value: admin
      - key: AUTH_PASSWORD
        sync: false

  - type: worker
    name: finance-worker
    runtime: docker
    plan: starter
    dockerfilePath: ./Dockerfile
    dockerCommand: celery -A tasks worker -B --loglevel=info
    envVars: *env

  - type: keyvalue
    name: finance-redis
    plan: starter
    maxmemoryPolicy: noeviction
    ipAllowList: []          # reachable only from your Render services

databases:
  - name: finance-db
    plan: basic-256mb
    postgresMajorVersion: "16"
```

If the YAML anchor (`&env` / `*env`) is rejected, repeat the `envVars` list
under the worker.

## 2. Create it

In the Render dashboard: **New → Blueprint**, then pick your fork. Render asks
for the `sync: false` values:

- `SECRET_KEY` and `ENCRYPTION_KEY`: generate as in
  [the overview](README.md#what-every-deployment-needs). Both services need the
  same values.
- `AUTH_PASSWORD`: the `Hash:` line from `python3 scripts/hash_password.py`, with
  single `$` signs.

The web service runs the migrations, then starts on `https://finance-web.onrender.com`.
Keep the worker at **one instance**: it also runs the scheduler.

The database's internal URL is `postgresql://...`, which the app rewrites for
asyncpg. Internal connections don't need TLS.

If a form fails with "Forbidden: cross-origin request blocked", add
`PUBLIC_HOSTS=finance-web.onrender.com` (plus any custom domain) to both
services.

## Updating

Render deploys the branch the blueprint watches on every push. To deploy only
releases, point the services at a branch you move to each new tag (for example
`git push origin v0.3.0:refs/heads/production --force`), or turn off auto-deploy
and use **Manual Deploy**. If the pre-deploy migration fails, the previous
version keeps running.

## Backups

Paid Render Postgres has daily backups and point-in-time recovery (see the
database's **Recovery** tab). Also download Settings → **Export Everything** now
and then.
