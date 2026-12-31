# Security hardening

This update does not change the database schema, stored bank credentials, or
financial records. It addresses the four findings from the application review.

## SimpleFIN requests

Setup tokens, returned access URLs, and previously saved access URLs are checked
before use. Requests require HTTPS, the exact host `bridge.simplefin.org`, and
port 443. IP addresses, lookalike domains, URL credentials in claim URLs, query
strings, fragments, control characters, and backslashes are rejected. Access URLs
must contain credentials. Redirects and environment-provided HTTP proxies are
disabled, and TLS certificate verification remains enabled.

This app supports the official SimpleFIN Bridge. An existing connection to that
host does not need to be reconnected. Custom/self-hosted SimpleFIN servers are
intentionally not accepted; do not weaken the host check to a substring or suffix
match to add one. Supporting another provider requires a reviewed trusted origin.
No tests contact SimpleFIN or use real bank credentials.

Sources: [SimpleFIN protocol](https://www.simplefin.org/protocol.html) and
[OWASP SSRF guidance](https://cheatsheetseries.owasp.org/cheatsheets/Server_Side_Request_Forgery_Prevention_Cheat_Sheet.html).

## CSV exports

Account names, descriptions, and category names that could be interpreted as
spreadsheet formulas receive a leading apostrophe. This applies after checking
leading whitespace, invisible characters, and Unicode compatibility forms.
`csv.writer` still handles quotes, commas, and newlines. Numeric amounts are not
modified, so expenses remain usable as negative numbers. The stored records are
unchanged. Literal CSV readers may display the added apostrophe; spreadsheet
import behavior varies. Preserve the protective prefix when re-exporting data.

Source: [OWASP CSV injection guidance](https://community.owasp.org/attacks/CSV_Injection).

The export contains every transaction, including hidden ones and those in
disabled accounts, which the app's totals leave out. The last two columns,
`Hidden` and `Account Active`, mark them; filter `Hidden = No` and
`Account Active = Yes` to match the app's totals.

**Export CSV** on the Transactions page exports what the filters show (search,
account, category, dates, money in/out, transfers), through the same filter code
as the list (`app/services/transaction_filters.py`), still including hidden rows
and disabled accounts. Settings → Export CSV exports everything.

## Property listing fetches and user links

**Refresh from Zillow/Redfin** is the only feature that fetches a URL the user
typed. `PropertyValuationService._fetch_with_headers` requests only http(s)
URLs on `zillow.com` or `redfin.com` (or a subdomain) with no credentials and
no non-default port (`is_listing_url`). It follows redirects itself, at most 5,
and checks every hop against the same rule, so a listing URL or a redirect can't
reach internal services (`redis`, `db`, `docker-socket-proxy`, cloud metadata).
`trust_env=False` keeps proxy environment variables out of it. A saved URL
outside the list is kept, but Refresh refuses it with a message.

Payment URLs and listing URLs must be http(s) when saved (`app/links.py`
`clean_link`, 400 otherwise). Templates render them through the `safe_href`
filter, which outputs nothing for any other scheme, so links saved before this
check can't run script. Any new user-entered link must use both.

## Uploads, regex rules and sessions

- `app/upload_limits.py` is the outermost middleware. It refuses the CSV import
  (5 MB) and PDF receipts (10 MB) by declared `Content-Length`, or once the bytes
  received pass the limit (plus 64 KB for the multipart framing), before the
  multipart parser spools the file to disk. A new upload route needs an entry in
  `app/main.py`.
- Regex category rules run through `categorizer.regex_search`: the `regex`
  package with a 50 ms limit per description. A rule that times out is skipped
  for the rest of the run, and patterns that time out against 500-character probes
  are refused on save.
- The login password check (PBKDF2) runs in a worker thread.
- A session stores an HMAC (keyed with `SECRET_KEY`) of the username and
  configured `AUTH_PASSWORD` value. A mismatch clears the session, so changing
  either signs everyone out. Sessions from before this was added are bound to the
  current credentials on their first request. `SESSION_MAX_AGE_DAYS` (default
  14) sets the cookie lifetime.

## Monitoring access

Dozzle and Uptime Kuma have no directly published ports. Caddy serves them at
`https://<APP_HOST>:8081` and `https://<APP_HOST>:3001` respectively. Dozzle uses
file-based authentication; Kuma retains its existing built-in login and data
volume. The dashboards are accessible from LAN browsers without an SSH tunnel.

Before deploying, create the private Dozzle credentials file and configure the
hostname. Follow [monitoring HTTPS deployment](monitoring-https.md). The credentials
file is excluded from Git and Docker build contexts. Without it, the Dozzle bind
mount fails instead of silently starting an unauthenticated log viewer.

## Local browser assets

Pinned npm packages supply HTMX, Chart.js, and its bundled date adapter. Tailwind
and DaisyUI are compiled to a static stylesheet. Neither application pages nor
the login page execute code from a CDN. The generated assets, SHA-256 manifest,
lockfile, and third-party licenses are committed. Production requires no frontend
build or external asset downloads. Developers must rebuild assets after changing
templates or classes; see [development → front-end assets](development.md#front-end-assets).

This change does not add a strict Content Security Policy: the app still uses
inline JavaScript and HTMX scripts. A strict policy needs a separate compatible
refactor; serving assets locally addresses the identified CDN dependency.

## Request limits, headers and untrusted data

- **Request bodies:** every form post is limited to 1 MB before it is read
  (`MAX_FORM_BYTES` in `app/main.py`); the receipt and CSV uploads keep their
  own larger limits. The public login form can't be used to fill the disk.
- **Headers:** every response carries `X-Frame-Options: DENY`,
  `Content-Security-Policy: frame-ancestors 'none'`, `nosniff` and
  `Referrer-Policy: same-origin` (`app/security_headers.py`).
- **Login:** the password is always checked, even for a wrong username, so
  response time doesn't reveal the username.
- **Bank data:** each SimpleFIN account and transaction is checked on its own.
  A non-numeric, NaN, Infinity or out-of-range amount, a missing or impossible
  date, or a missing id skips that row (reported with the sync's warnings)
  instead of being stored or failing the whole sync; names and descriptions
  are cut to their column sizes.
- **Form text:** text saved to a sized column is checked against that column
  (`app/text.py`), so an over-long value is a 400, not a database error.
  Category colours must be `#rrggbb` (`app/colors.py`); a stored value that
  isn't renders as grey.
- **Docker API:** the read-only socket proxy is on its own internal network,
  shared only with Uptime Kuma and Dozzle, because its inspect API shows every
  container's environment. Create Kuma's admin account right after the first
  start.
- **Backups:** database dumps and volume backups are written readable by their
  owner only (`umask 077`); `backup_db.sh` also tightens older dumps.

## Repository

The repository is public. Commits are scanned for secrets on every push and
pull request (gitleaks with this app's rules, and GitHub's secret scanning with
push protection, once turned on in the repository settings), and Dependabot
proposes dependency updates weekly and, with security updates turned on,
security fixes as soon as they're published, alongside CI's `pip-audit` job. See
[development: Dependabot](development.md#dependabot) and
[secret scanning](development.md#secret-scanning).

## Deploy

The monitoring configuration now requires one-time Dozzle credential setup and
moves ports 3001/8081 from the dashboard containers to Caddy. Follow the individual
commands in [monitoring HTTPS deployment](monitoring-https.md), which also deploy
the other security fixes. Revision 023 should already be installed; there is no
new database migration. Test login, charts, a manual sync, and both monitoring
logins after deployment.
