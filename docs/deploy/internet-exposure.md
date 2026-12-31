# Putting it on the internet

Lantern was built for a private network: one household behind a home
router. A VPS or hosting platform makes it reachable by anyone who finds the
address, and automated scanners find new HTTPS sites within minutes. The app
holds a summary of your whole financial life and a read-only bank connection.

## The safest option: don't expose it

Keep the server private and reach it over a VPN:

- **[Tailscale](https://tailscale.com/)** (free for personal use): install it on
  the server and on your phone and laptop. Only your devices can reach the app.
  On a VPS, also close ports 80 and 443 in the provider's firewall.
- **WireGuard** on your router or the VPS, if you'd rather run it yourself.

Nothing below is needed in that case.

## If it must be public

**Put an access proxy in front.** A login wall that runs before the app sees a
request, such as [Cloudflare Access](https://www.cloudflare.com/zero-trust/products/access/)
(free for small teams), removes most of the risk. Scanners never reach the app's own
login page.

**What the app does on its own:**

- One username and password, stored as a PBKDF2 hash when you use
  `scripts/hash_password.py`. There's no two-factor login.
- Login attempts are limited to 5 a minute per client IP address.
- Cookies are `Secure`, `HttpOnly` and `SameSite=Lax`, and form posts from other
  sites are refused.
- The SimpleFIN access URL is encrypted in the database with `ENCRYPTION_KEY`.
- `/health` and `/health/jobs` are public but show no details.

**What you must do:**

1. **Use a long random password**, 16 characters or more from a password
   manager, stored as a hash. With no two-factor login, the password is the main
   defence.
2. **Keep `AUTH_ENABLED=true`.**
3. **Open only ports 80 and 443** (and 22 for SSH, ideally limited to your IP).
   Keep Uptime Kuma (3001) and Dozzle (8081) behind the firewall
   ([VPS guide](vps.md#monitoring-dashboards)).
4. **Update.** Follow new releases. CI audits the pinned dependencies for known
   vulnerabilities on every change.
5. **Keep backups off the server**, and keep `ENCRYPTION_KEY` in a password
   manager.
6. **SSH:** key-only login (`PasswordAuthentication no`), and unattended security
   updates (`sudo apt install unattended-upgrades`).

## Known limits

- **The login rate limit depends on the proxy.** Uvicorn trusts the
  `X-Forwarded-For` header and takes its first address as the client's. Caddy
  in this repo replaces that header with the real address, so the limit works
  on a Compose install. A platform proxy that adds to the header a client sent,
  instead of replacing it, lets a client pick its own address and get around
  the limit. A strong password still holds. An access proxy in front avoids the
  question.
- **Only some security headers are sent.** Every response refuses framing
  (`X-Frame-Options: DENY`, `frame-ancestors 'none'`) and content sniffing,
  and limits the referrer to this site. There is no HSTS and no strict
  Content-Security-Policy (the templates still use inline scripts). All
  scripts are served from the app itself. To add HSTS on a VPS, put
  `header Strict-Transport-Security "max-age=31536000"` in the first site block
  of the `Caddyfile`.
- **One user.** There are no accounts, roles or audit log. Anyone who has the
  password sees and can change everything.

Found a security problem? See [CONTRIBUTING.md](../../CONTRIBUTING.md#reporting-a-bug-or-asking-for-a-feature).
