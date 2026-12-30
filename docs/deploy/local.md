# Run it on your computer

To try Lantern, or to develop it. About 10 minutes, with Docker Desktop
(macOS, Windows) or Docker Engine (Linux) installed.

```bash
git clone https://github.com/samteplov/lantern-finance.git
cd lantern-finance
cp .env.example .env
```

Edit `.env`:

```env
APP_HOST=localhost
SECRET_KEY=replace-with-a-long-random-string
ENCRYPTION_KEY=replace-with-a-fernet-key
AUTH_USERNAME=admin
AUTH_PASSWORD=replace-with-a-strong-password
```

Replace all three example values (the app refuses to start with the example `SECRET_KEY` or `AUTH_PASSWORD`):

- `SECRET_KEY`: `python3 -c "import secrets; print(secrets.token_urlsafe(48))"`
- `ENCRYPTION_KEY`: `python3 -c "import base64, os; print(base64.urlsafe_b64encode(os.urandom(32)).decode())"`
- `AUTH_PASSWORD`: a password of your own

Leave the database and Redis lines as they are. Then create the log viewer's
login (Dozzle doesn't start without one) and start everything:

```bash
python3 scripts/setup_dozzle_auth.py --username admin
docker compose up -d --build
```

The first build takes a few minutes. Open <https://localhost>, accept the
browser's certificate warning (Caddy made its own certificate), and sign in with
`AUTH_USERNAME` and `AUTH_PASSWORD`.

**See it with data.** A fresh install is empty. To look around with a year of
made-up accounts and transactions:

```bash
docker compose run --rm app python scripts/seed_demo.py
```

It only runs on an empty database. To start over later with real data, remove
everything with `docker compose down -v`. That deletes the database.

**Stop and start:** `docker compose stop`, then `docker compose start`.

For live reload while changing the code, see [development](../development.md).
To keep it running for daily use, move to [a home server](home-server.md).
