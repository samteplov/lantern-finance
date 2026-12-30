# Cloud VPS (AWS, DigitalOcean, Hetzner, Azure)

The [home-server setup](home-server.md) on a rented Linux server, with a real
domain name and a browser-trusted Let's Encrypt certificate. It's the same
Docker Compose stack, deploy script and backups.

> **This puts your finances on the public internet.** Read
> [Putting it on the internet](internet-exposure.md) first. A VPN-only server
> (Tailscale on the VPS, no public ports) avoids most of the risk. In that case,
> follow the home-server guide on the VPS instead.

## 1. Create the server

Any provider works: 2 GB of RAM or more, Ubuntu 24.04 LTS, 25 GB or more of disk.

| Provider | A size that fits | About (Dec 2026) | Firewall |
|---|---|---|---|
| AWS Lightsail | 2 GB / 2 vCPU | $12/month | instance → Networking → IPv4 firewall |
| AWS EC2 | t3.small or t4g.small (2 GB) | ~$12–15/month + disk | security group |
| DigitalOcean | Basic droplet 2 GB | $12/month | Networking → Firewalls |
| Hetzner Cloud | CX23 (4 GB) | €6/month (stock varies) | Firewalls |
| Azure | B1ms (2 GB) | ~$15/month + disk | network security group |

Add your SSH key when creating it. In the provider's firewall, **allow only
TCP 22 (SSH), 80 and 443**. Use the provider's firewall rather than `ufw` on
the server: ports published by Docker bypass `ufw`. The firewall also keeps the
monitoring dashboards on 3001 and 8081 off the internet (reach them over SSH,
[below](#monitoring-dashboards)).

## 2. Point a domain at it

Create a DNS `A` record (and `AAAA` for IPv6) for a name such as
`finance.example.com`, pointing at the server's public IP. Let's Encrypt checks
it over port 80, so it must resolve before you start Caddy.

## 3. Install Docker

```bash
ssh ubuntu@<server-ip>          # the user is root on DigitalOcean and Hetzner
sudo apt-get update && sudo apt-get install -y git python3
curl -fsSL https://get.docker.com -o get-docker.sh && sudo sh get-docker.sh
sudo usermod -aG docker $USER && exit     # log in again to use docker without sudo
```

The convenience script is the quick way. Docker's
[apt repository instructions](https://docs.docker.com/engine/install/ubuntu/)
are the long-term way, and either works. DigitalOcean and Hetzner also offer
images with Docker already installed.

## 4. Install the app

```bash
git clone https://github.com/samteplov/lantern-finance.git
cd lantern-finance
git checkout --detach "$(git tag --list 'v[0-9]*' --sort=-v:refname | grep -v -e - | head -n 1)"   # the newest release
cp .env.example .env
```

In `.env`, set everything as in the
[home-server guide](home-server.md#install), plus these two lines:

```env
APP_HOST=finance.example.com
CADDY_TLS=you@example.com
```

`CADDY_TLS` set to an email address makes Caddy get a Let's Encrypt certificate
for `APP_HOST` (the email is for expiry notices), instead of using its private
CA. Use a long random `AUTH_PASSWORD`, stored as a hash
(`python3 scripts/hash_password.py`).

```bash
python3 scripts/setup_dozzle_auth.py --username admin
docker compose up -d --build
docker compose logs caddy | grep -i certificate      # "certificate obtained successfully"
```

Open `https://finance.example.com`. There's no certificate warning this time.

## 5. Backups, reboots, updates

```bash
sudo bash scripts/install_boot_unit.sh
./scripts/install_db_backup_cron.sh
```

A VPS disk can disappear with the server. **Copy `backups/postgres/` off the
machine**, for example a nightly `rclone copy` or `rsync` to object storage or a
home machine, and turn on the provider's snapshots ($1–3/month). Updates use
`scripts/deploy.sh`, as on a home server ([operations](../operations.md)).

## Monitoring dashboards

With the firewall above, Uptime Kuma (3001) and Dozzle (8081) aren't reachable
from the internet. Open them through an SSH tunnel:

```bash
ssh -L 3001:localhost:3001 -L 8081:localhost:8081 ubuntu@<server-ip>
```

Then browse to `https://finance.example.com:3001`, after adding
`127.0.0.1 finance.example.com` to your computer's hosts file for the duration,
or use Tailscale. An uptime monitor running somewhere else (Uptime Kuma at home,
or a free external checker) watching `https://finance.example.com/health/jobs`
also tells you when the server or the nightly jobs stop.
