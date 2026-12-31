# Home server

The recommended setup: a small always-on Linux machine on your home network,
such as a mini PC, a NAS that runs Docker, or an old laptop. Caddy serves the app
over HTTPS with its own private certificate authority, and nothing is exposed
to the internet.

**You need** a 64-bit Linux machine with 2 GB of RAM or more (4 GB is
comfortable) and 10 GB or more of free disk. Install Docker Engine with the
Compose plugin ([Docker's instructions](https://docs.docker.com/engine/install/)),
plus `git` and `python3`.

## Install

```bash
git clone https://github.com/samteplov/lantern-finance.git
cd lantern-finance
git checkout --detach "$(git tag --list 'v[0-9]*' --sort=-v:refname | grep -v -e - | head -n 1)"   # the newest release
cp .env.example .env
```

Set at least these values in `.env`:

```env
APP_HOST=mini

POSTGRES_USER=your_db_user
POSTGRES_PASSWORD=your_db_password
POSTGRES_DB=finance
DATABASE_URL=postgresql+asyncpg://your_db_user:your_db_password@db:5432/finance

REDIS_URL=redis://redis:6379/0

SECRET_KEY=replace-with-a-long-random-string
ENCRYPTION_KEY=replace-with-a-fernet-key
AUTH_ENABLED=true
AUTH_USERNAME=admin
AUTH_PASSWORD=replace-with-a-strong-password
```

- `APP_HOST` is the name or IP address you'll type in the browser, such as the
  machine's hostname (`mini`) or LAN IP (such as `192.168.1.50`). Use a bare name: no
  `https://`, port or path.
- `SECRET_KEY`: `python3 -c "import secrets; print(secrets.token_urlsafe(48))"`
- `ENCRYPTION_KEY`: `python3 -c "import base64, os; print(base64.urlsafe_b64encode(os.urandom(32)).decode())"`.
  Save a copy in a password manager. Changing it later makes the stored bank
  connection unreadable.
- `AUTH_PASSWORD`: best as a hash. `python3 scripts/hash_password.py` prints
  one, already written with `$$` as `.env` needs.

The app refuses to start while `SECRET_KEY` or `AUTH_PASSWORD` is still an example value. Every
setting is described in [configuration](../configuration.md).

Create the login for Dozzle, the log viewer (it refuses to start without one;
if Docker needs `sudo` on your machine, run the helper with `sudo python3`), then
start everything:

```bash
python3 scripts/setup_dozzle_auth.py --username admin
docker compose up -d --build
docker compose ps            # app and worker "Up", migrate "Exited (0)"
```

Open:

- `https://<APP_HOST>`: Lantern
- `https://<APP_HOST>:3001`: Uptime Kuma. Create its admin account **right after the first start**: until then, anyone on your network who opens it first can claim it, and Kuma can read the Docker API (which shows every container's settings, the app's secrets included).
- `https://<APP_HOST>:8081`: Dozzle logs

Then follow the [first-time setup](../user-guide.md#first-time-setup): connect
SimpleFIN, set your time zone and review the categories.

## Trust the certificate

Caddy signs the site with its own certificate authority (CA), so each device
warns once. To stop the warnings, install Caddy's root certificate on each
device:

```bash
docker compose exec -T caddy cat /data/caddy/pki/authorities/local/root.crt > lantern-ca.crt
```

Copy `lantern-ca.crt` to the device and add it to the trusted roots:
Keychain Access → System → "Always Trust" on macOS, "Trusted Root Certification
Authorities" on Windows, Settings → Security → Install a certificate on
Android, or install the profile and enable it under Settings → General → About
→ Certificate Trust Settings on iOS. The CA lives in the `caddy_data` volume.
Back it up ([operations](../operations.md#backing-up-non-database-volumes)),
or every device will have to trust a new one.

## Make it survive reboots and disk failures

```bash
sudo bash scripts/install_boot_unit.sh       # restart in the right order after a reboot
./scripts/install_db_backup_cron.sh          # nightly database backups + weekly restore check
```

Backups land in `backups/postgres/` on the same disk. Copy them to another
machine or cloud storage too. Details in [operations](../operations.md#backups).

## Reaching it away from home

Don't forward ports on your router. Use a VPN instead.
[Tailscale](https://tailscale.com/) is the easiest: install it on the server and
your phone, and use the server's Tailscale name or IP as `APP_HOST` (or add it
to your DNS). A WireGuard server on your router works too.

## Updating

```bash
scripts/deploy.sh
```

The deploy script fetches the newest release tag, backs up the database, builds
the new version while the site stays up, migrates, switches over, checks the
result, and keeps the last three versions for rollback. See [operations](../operations.md#deploying-an-update).
