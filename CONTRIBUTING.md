# Contributing

Thanks for your interest. Lantern holds years of real financial data
for the people who run it, so changes are held to a few firm rules. Most of
them are enforced by tests.

- Set up, run and test the code: [docs/development.md](docs/development.md)
- How it fits together: [docs/architecture.md](docs/architecture.md)
- How every total is defined: [docs/metrics.md](docs/metrics.md)

Code comments and the changelog cite item IDs such as `UI-43`, `C-11` or
`ENG-12` (sometimes as "ROADMAP UI-43"). They come from the maintainer's task
list, which isn't in the repository; the changelog entry for each describes it.

## Reporting a bug or asking for a feature

Open an issue with what you did, what you expected and what happened. Include
the version from Settings → About. **Never paste real financial data, bank
names, `.env` values or SimpleFIN URLs into an issue.** Describe the shape of
the problem with made-up numbers instead.

For a security problem, don't open a public issue. Use GitHub's
[private vulnerability reporting](https://docs.github.com/en/code-security/security-advisories/guidance-on-reporting-and-writing-information-about-vulnerabilities/privately-reporting-a-security-vulnerability)
on this repository.

## Pull requests

1. Fork, then branch from `main`.
2. Make the change with its tests and docs (below).
3. Run `pytest` (on Postgres too, if you touched queries, migrations or sync)
   and `node --test tests/*.test.cjs`.
4. Open the pull request with what changed and why. Name any total that moves.

CI has to pass before merging.

## Rules for every change

**Tests come with the change.** New or changed behaviour has tests in the same
pull request: `tests/test_<area>.py` for Python, and `tests/*.test.cjs`
(`node:test`) for JavaScript in `app/static/js/`. A bug fix has a test that
fails without the fix. Changes to sync, migrations or database constraints are
also covered in `tests/test_sync_postgres.py`, where SQLite can't reproduce
Postgres.

**New pages go in the smoke test.** Add each new GET page or partial to `PAGES`
in `tests/test_page_smoke.py`, or to `EXEMPT` with a reason. If it needs data
the seed lacks, extend `tests/seed_data.py`.

**Totals don't move by accident.** When `tests/test_totals_characterization.py`
fails, either fix the change, or, if the total was meant to move, regenerate the
golden file, review its diff and say which totals moved and why.

**Docs move with the code.** Update what the change makes stale: `README.md`,
the matching file in `docs/`, and `CHANGELOG.md` under `## [Unreleased]` for
anything a user would notice ([Keep a Changelog](https://keepachangelog.com/)).

**Backward compatibility is the default.** People upgrade in place with their
own data:

- Migrations add and preserve. Add nullable columns or columns with defaults,
  backfill explicitly, and never drop or rename a column or table, or rewrite
  financial records, as a side effect. Every migration has a working
  `downgrade()`.
- Existing `.env` variables, stored settings, password-hash formats, routes and
  query parameters keep working. New configuration has a safe default. Nothing
  may change how `ENCRYPTION_KEY` encrypts stored credentials.
- Sync never overwrites a user's edits to a transaction or account.
- Existing totals are calculated the same way unless changing them is the point
  of the pull request, and then the pull request says so.

A change that can't be backward compatible (data rewrite, a required new
setting, a removed route) needs agreement in an issue first, and its upgrade
steps go in the changelog.

## Dependency updates and secrets

Dependabot opens dependency PRs every Monday and on security advisories; how
to land them, and which upgrades are held back on purpose, is in
[docs/development.md](docs/development.md#dependabot). Every push is scanned
for secrets ([secret scanning](docs/development.md#secret-scanning)): never
commit a real key, password or SimpleFIN URL, even in a test.

## Code conventions

- **Routers are thin.** Logic goes in `app/services/`; totals go through
  `CalculationService` and the shared conditions in `app/services/calc/filters.py`.
- **Money is `Decimal`**, parsed with `app/money.py`, never `float`. Format it in
  templates with the `money` filter.
- **Time:** `local_today()` for "today" and `utcnow()` for stored timestamps,
  never `date.today()` or `datetime.utcnow()`.
- **Input:** path IDs with `app/ids.py` `parse_uuid()`, months with
  `app/periods.py`, user URLs with `app/links.py` `clean_link()`.
- **Templates:** every form control has an accessible name, static files are
  linked with `static_url()`, and a page that draws a chart includes
  `partials/chart_scripts.html`.
- **Outside calls** (prices, listings) are cached with
  `app/services/ttl_cache.py` and wrapped in `timed()`. A sample of each
  response format lives in `tests/fixtures/external`.

There's no formatter enforced. Match the code around you: plain names, short
functions, and comments that say *why*.

## License

By contributing, you agree that your contributions are licensed under the
[MIT License](LICENSE).
