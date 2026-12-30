# Monitoring login and HTTPS

Caddy now serves all three browser interfaces using its existing internal CA:

| Service | URL with the default hostname | Login |
| --- | --- | --- |
| Lantern | `https://mini` | Existing finance login |
| Dozzle | `https://mini:8081` | New Dozzle username/password |
| Uptime Kuma | `https://mini:3001` | Existing Kuma login |

`APP_HOST` in `.env` sets the hostname or LAN IP for all three. Use the hostname
already used to open Lantern, without a scheme, port, or path. Its default
is `mini`. This does not create DNS records: the name must already resolve on your
LAN. Certificates are shared across ports; keep the existing Caddy volumes so
previously trusted devices keep trusting the same CA.

Only Caddy publishes ports 3001/8081. Dashboard containers remain reachable on
Docker's internal network. HTTPS secures the browser connection; each service
handles its own authentication. Kuma's existing account, 2FA, monitors, and other
settings stay in the unchanged `uptime_kuma_data` volume. Confirm Kuma authentication
is enabled if you previously turned it off. No finance database migration is needed.

Dozzle is pinned to v11.1.0 so the credential generator and server use the same
format. Its account has the `none` role (log viewing only), and shell/container
actions are explicitly disabled. The existing restricted Docker socket proxy
remains in use; Dozzle is not given the raw Docker socket.

## Deploy an existing installation

Run from the production repository directory, one command at a time. Stop if a
command fails. Prefix Docker commands with `sudo` if your server requires it;
use `sudo python3` for the credential helper in that case too.

First stop the bind-mounted application before pulling the source update:

```sh
docker compose stop -t 120 app worker
```

```sh
git pull --ff-only
```

Edit `.env` to set `APP_HOST=mini` (or your actual existing hostname/IP). If you
previously customized `Caddyfile` directly, preserve any unrelated customization
and use the new `APP_HOST` site addresses for these three services.

Pull the pinned Dozzle image and create its login. The helper prompts for the
password; do not put the password in a command or send it through chat.

```sh
docker compose pull dozzle
```

```sh
python3 scripts/setup_dozzle_auth.py --username admin
```

Only hashed credentials are written to `secrets/dozzle/users.yml`, with mode 0600.
The file is Git-ignored and excluded from Docker build contexts. Dozzle won't
start if it is missing. Keep a secure backup of this file with the server secrets.
If credentials already exist, the helper refuses to overwrite them. Use
`--replace` only if you intend to replace the single-user file and rotate the login.

Validate configuration and rebuild the application images for the other security
fixes included in this update:

```sh
docker compose config --quiet
```

```sh
docker compose run --rm --no-deps caddy caddy validate --config /etc/caddy/Caddyfile --adapter caddyfile
```

```sh
docker compose build app worker migrate
```

Stop the old monitoring/proxy containers before assigning their ports to Caddy.
This briefly interrupts browser access, but preserves their named volumes:

```sh
docker compose stop caddy dozzle uptime-kuma
```

```sh
docker compose up -d --no-deps --force-recreate app worker dozzle uptime-kuma caddy
```

```sh
docker compose ps
```

```sh
docker compose logs --tail=100 caddy dozzle uptime-kuma app worker
```

Open the HTTPS URLs above. A fresh/private browser window should require the
Dozzle and Kuma logins before showing logs or monitoring administration. Check
Lantern's login and charts too. No SSH tunnel is required. Keep these
services LAN-only; don't forward their ports through your router.

Do not use `docker compose down -v`: that deletes persistent data. An authentication
or proxy setup issue does not require deleting any database or named volume.

## Password changes and backups

Run the helper again with `--replace`, then recreate Dozzle (not just restart it),
because the helper atomically replaces the credentials file and Docker bind
mounts can otherwise retain the old inode:

```sh
python3 scripts/setup_dozzle_auth.py --username admin --replace
```

```sh
docker compose up -d --no-deps --force-recreate dozzle
```

`secrets/dozzle/users.yml` is the source of the login configuration. `dozzle_data`
contains UI preferences, not finance records. Back up the credentials file
separately; the existing database backup script does not cover it.

References: [Dozzle authentication](https://dozzle.dev/guide/authentication/simple),
[Caddy site addresses](https://caddyserver.com/docs/caddyfile/concepts#addresses),
and [Kuma reverse proxy guidance](https://github.com/louislam/uptime-kuma/wiki/Reverse-Proxy).
