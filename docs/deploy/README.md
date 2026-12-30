# Deploying Lantern

Lantern is built for **one household on a private network**, and the
home-server setup is the one in daily use. Every other option runs the same
Docker image.

| Option | Good for | Runs | Rough cost | Guide |
|---|---|---|---|---|
| **Your computer** | Trying it out, development | Docker Compose | free | [local.md](local.md) |
| **Home server** ⭐ | Daily use: a mini PC, NAS or old laptop on your LAN | Docker Compose + Caddy (private CA) | the hardware | [home-server.md](home-server.md) |
| **Cloud VPS** | No hardware at home; AWS Lightsail/EC2, DigitalOcean, Hetzner, Azure VM | Docker Compose + Caddy (Let's Encrypt) | ~$6–30/month | [vps.md](vps.md) |
| **Fly.io** | Managed containers | web + worker machines, Managed Postgres, Upstash Redis | ~$10–20/month | [fly.md](fly.md) |
| **Render** | Managed containers from a blueprint | web service, background worker, Postgres, Key Value | ~$25+/month (worker isn't free) | [render.md](render.md) |
| **Railway** | Managed containers, quick setup | two services, Postgres and Redis templates | usage-based, ~$5–20/month | [railway.md](railway.md) |
| **Azure Container Apps** | You already use Azure | two container apps, a migration job, Flexible Server, Managed Redis | ~$40+/month | [azure-container-apps.md](azure-container-apps.md) |
| **Supabase** (database only) | A managed Postgres for any of the above | — | free tier, or $25/month Pro | [supabase.md](supabase.md) |

Prices are rough, from the providers' pages in December 2026. Check them
before you choose.

> **Tested and untested.** The local and home-server setups are what the
> project runs and tests. The VPS guide is the same Compose setup with a public
> certificate. The Fly.io, Render, Railway, Azure and Supabase guides follow the
> providers' documentation but **haven't been run end to end**. Expect to
> adjust a step, and please open an issue or pull request with what you find.

## Before you put it on the internet

A VPS or platform deployment is reachable by anyone who finds the address.
Read [Putting it on the internet](internet-exposure.md) first. In short: use a
strong, hashed password, consider a VPN or an access proxy in front, and keep
backups somewhere else.

## What every deployment needs

**Processes.** One image runs as three things:

| Process | Command | How many |
|---|---|---|
| web | the image's default command (Uvicorn on `$PORT`, default 8000) | 1 is plenty |
| worker | `celery -A tasks worker -B --loglevel=info` | **exactly 1**: it also runs the scheduler, so two would run every scheduled job twice |
| migrations | `alembic upgrade head` | once per deploy, before the new web and worker start |

**Services.** PostgreSQL (16 is what's tested; newer versions should work) and
Redis 7 or a compatible service such as Valkey.

**Settings.** At least `DATABASE_URL`, `REDIS_URL`, `SECRET_KEY`,
`ENCRYPTION_KEY` and `AUTH_PASSWORD` ([configuration](../configuration.md)).
Generate the secrets with plain Python, no packages needed:

```bash
python3 -c "import secrets; print(secrets.token_urlsafe(48))"                        # SECRET_KEY
python3 -c "import base64, os; print(base64.urlsafe_b64encode(os.urandom(32)).decode())"  # ENCRYPTION_KEY
python3 scripts/hash_password.py                                                       # AUTH_PASSWORD hash
```

Keep a copy of `ENCRYPTION_KEY` in a password manager. Without it, a restored
database can't read its stored bank connection.

**HTTPS.** Login and message cookies are marked `Secure`, so browsers only send
them over HTTPS (or to `localhost`). Every option here gives you HTTPS.

**Outbound network.** The worker calls SimpleFIN for bank data, and Yahoo
Finance and the TSP site for prices. Yahoo sometimes rate-limits or blocks
shared cloud IP addresses. If prices stop updating on a cloud host, holdings
keep their last price, the Investments page shows a "stale" badge, and
`/health/jobs` reports the failure.

## Hosted Postgres and Redis URLs

- **Postgres.** Paste the URL the provider gives you. `postgres://...` and
  `postgresql://...` are rewritten to `postgresql+asyncpg://...` automatically,
  and `?sslmode=require` becomes asyncpg's `?ssl=require`. A provider that
  requires TLS but gives a URL without it needs `?ssl=require` added.
- **Redis over TLS** (`rediss://...`): add `?ssl_cert_reqs=required` to the end.
  Celery refuses a `rediss://` result backend without it.
- **Connection poolers:** use session mode, or a direct connection. A
  transaction-mode pooler (PgBouncer or Supavisor on port 6543) breaks asyncpg's
  prepared statements.

## If every form says "Forbidden: cross-origin request blocked"

Your platform's proxy isn't passing the browser's `Host` header on. Set
`PUBLIC_HOSTS` to the address in your browser's address bar, for example
`PUBLIC_HOSTS=myapp.onrender.com`, and redeploy
([details](../configuration.md#public_hosts)).

## Backups

Platforms back up their managed Postgres, but check how far back and whether
you can download a copy. Settings → **Export Everything** downloads all your
data as JSON and CSV at any time. On a Compose install, use the backup scripts
in [operations](../operations.md#backups).
