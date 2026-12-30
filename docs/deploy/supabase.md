# Supabase (managed Postgres)

> **Untested end to end.** This follows Supabase's documentation as of December
> 2026. Please report what you had to change.

Supabase can be the database for any of the other setups. Lantern uses
it as plain PostgreSQL, with none of Supabase's auth, API or storage features.
You still need somewhere to run the web and worker processes, and a Redis.

**Why you might:** managed backups, a web SQL editor, and no database to look
after.
**Why you might not:** your financial data then lives with another provider,
and the free tier pauses projects after about a week without activity. The
app's nightly jobs normally count as activity.

## 1. Create the project

Create a project at [supabase.com](https://supabase.com/), choosing a region
near where the app runs, and save the database password. Supabase runs a newer
Postgres than 16. The app's migrations use ordinary SQL, but that combination
hasn't been tested.

## 2. Pick the right connection string

In the project, open **Connect**. Use one of these two, **never the transaction
pooler on port 6543**, which breaks asyncpg's prepared statements:

| Connection | When | Looks like |
|---|---|---|
| **Direct** | The app's host has IPv6 (most VPSs; check with `curl -6 https://ifconfig.co`) | `postgresql://postgres:<password>@db.<ref>.supabase.co:5432/postgres` |
| **Session pooler** | IPv4 only (most platforms, many home networks) | `postgresql://postgres.<ref>:<password>@aws-0-<region>.pooler.supabase.com:5432/postgres` |

Add `?sslmode=require` to the end. The app rewrites the URL for asyncpg
(`postgresql+asyncpg://...?ssl=require`). URL-encode special characters in the
password (`@` → `%40`, `#` → `%23`, `/` → `%2F`).

## 3. Use it

Set `DATABASE_URL` to that string wherever the app runs, then run the
migrations once (`alembic upgrade head`). The deploy guides' release or
pre-deploy step does this.

**With Docker Compose** ([home server](home-server.md), [VPS](vps.md)): put the
Supabase URL in `.env` as `DATABASE_URL`. The bundled `db` container still
starts, because the other services depend on it, but holds nothing. The
`scripts/backup_db.sh` backups and the deploy script's pre-deploy dump read
that local container, so they **don't** back up Supabase. Rely on Supabase's
backups and Settings → **Export Everything**, or run `pg_dump` against the
Supabase URL from a cron job.

## Backups

Free projects have no downloadable backups. Pro ($25/month) has daily backups
for 7 days, with point-in-time recovery as an add-on. Export your data
regularly either way.
