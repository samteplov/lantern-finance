# Sync integrity fixes (revision 023)

Each account now syncs inside a savepoint. An account failure rolls back only that
account's changes, and success counts are added only after its savepoint finishes.
The final commit still commits the run as a whole: a lost database connection or
failed final commit must be treated as a failed run, not durable partial success.

SimpleFIN transaction IDs are now unique per `(account_id, simplefin_id)`, matching
the provider's contract. Repeated syncs still skip existing transactions without
rewriting amounts, categories, descriptions, visibility, or manual transfer edits.
Multiple manual transactions with a null SimpleFIN ID remain valid.

Account-level user edits are kept too. The bank's account name is used only when
sync first creates the account; after that, sync never changes an account's name or
its enabled/disabled state. A disabled account still imports transactions and
balance snapshots (so its history is complete if you re-enable it), but it stays
out of totals. Sync still updates the institution name, which isn't editable.

Revision 023 creates the replacement unique constraint before dropping the old
one. It does not insert, update, or delete financial records. PostgreSQL executes
the migration transactionally. The DDL can briefly lock the transactions table.
Account merges with overlapping non-null SimpleFIN IDs return a conflict instead
of deleting or combining either transaction.

## Transfer detection (C-12)

Sync decides `is_transfer` once, when it first inserts a transaction
(`SyncService._sync_transaction`). Existing rows are skipped (`ON CONFLICT DO
NOTHING`), so a later sync never changes a flag, including one set by hand.
Flagged rows are left out of every income, spending, contribution and
withdrawal total.

The decision is `SyncService.decide_is_transfer`. A new row is flagged when:

- its description says `transfer`, `xfer` or `wire` (whole words), **unless** it's
  on a savings or investment account and a category rule put it in a category
  with an Investment Flow Type (contribution, employer match or withdrawal). That
  side is the one counted in Saved & invested; the checking side stays flagged
  even when the same rule matches it, because Saved & invested adds up the
  absolute amount of every unflagged row in a flow category, so counting both
  sides would double the move. A "transfer" that is really a fee (`_is_fee`:
  `fee(s)`, `service`/`svc` `charge`/`chg`, `wire`/`transfer`/`xfer` `charge`/`chg`)
  isn't flagged either, unless the fee words are only "no fee", "fee-free" or
  "fee waived". Or
- it's a credit card payment (`_is_card_payment`):
  - money **into** a credit card account described as a payment ("PAYMENT THANK
    YOU"), and not a refund, reversal or return; or
  - money **out of** any other account described as a payment that names a card
    issuer or a credit card (`credit card`/`credit crd`, `crcardpmt`,
    `cardmember`, `card services`, `applecard`, `amex`, `american express`, or
    `discover`/`visa`/`mastercard` followed by `epayment`/`autopay`/`online`/...),
    and not a debit-card purchase, a loan payment, or a "card on file" or
    "card 1234" charge. This side is flagged only when an active credit card
    account is synced (or new in this run); otherwise the payment is the only
    record of that spending. A card that isn't linked while another one is gets
    its payments hidden: the user can unflag them.

A bare "card" or "discover" is not enough: those phrases are common on
debit-card purchases and loan payments, and a false match hides real spending.
A miss only counts the payment as spending, as before.

Payment apps (Zelle, Venmo, PayPal, Cash App) aren't flagged for naming the app;
a description that also says "transfer" or "xfer" still is.

Each sync's stats include `transfers_flagged`, the number of new rows it
flagged. The manual sync result (success or "Sync Failed") shows it with a link
to `/transactions?transfer=only` (the Transactions page's Type filter). Every
sync that returns stats, including a partial one, stores it in the
`last_sync_transfers_flagged` setting for the Settings page: the accounts that
synced were committed, and a later sync never counts their rows again.

The tests are in `tests/test_sync.py` (patterns) and `tests/test_sync_postgres.py`
(`test_sync_transfer_detection`, `test_card_payment_counts_when_the_card_is_not_synced`,
`test_resync_never_changes_existing_transfer_flags`).

## Deployment

Back up first and keep both the web app and worker stopped until the migration
and matching code are installed. These commands are for the deployed Compose
project, after updating its source code:

```sh
mkdir -p backups
# Stop scheduled syncs and prevent manual syncs during the schema/code change.
docker compose stop app worker
docker compose exec -T db sh -c 'pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" -Fc' > "backups/before_023_$(date +%Y%m%d_%H%M%S).dump"
# Check that pg_dump succeeded; do not continue if the backup failed.
docker compose build app worker migrate
docker compose run --rm migrate
# Only continue after the migration succeeds.
docker compose up -d app worker
```

Check the next sync's per-account results. A normal sync can recover previously
skipped transactions only within its requested history window (currently 90 days)
and the provider's available history. The migration alone does not recover missing
records. Newly recovered transactions can change historical report totals.

Do not run the old importer against revision 023: its conflict target no longer
matches a unique constraint. Downgrading creates the original global constraint
first; if IDs now overlap between accounts, PostgreSQL rejects the downgrade and
keeps the data and revision 023 constraint intact. Never delete records just to
force a downgrade. Restoring a backup also discards changes made after that backup,
so prefer correcting deployment issues forward when new data has already synced.

## Regression tests

Use the project runtime dependencies plus `pytest` and `pytest-asyncio`. The tests
ignore the local `.env` and generate a temporary encryption key when needed.

The PostgreSQL tests require an explicit `TEST_DATABASE_URL` using the asyncpg
SQLAlchemy driver. Use a **disposable PostgreSQL database**, never the personal
finance database. Each test creates and drops a random `sync_test_*` schema;
no test falls back to the app's `DATABASE_URL`.

```sh
TEST_DATABASE_URL=postgresql+asyncpg://USER:PASSWORD@127.0.0.1:PORT/TEST_DB \
  python -m pytest tests/test_sync_postgres.py -q
```

The tests run the historical migrations through revision 022 before testing 023.
They cover field-for-field preservation across upgrade/downgrade, rejection of
unsafe downgrade, real database errors at different account positions, errors on
savepoint exit, recovery on retry, cross-account IDs, within-account duplicate
rejection, preservation of manual edits, manual-account exclusion, and safe merges.
Without `TEST_DATABASE_URL`, PostgreSQL tests are explicitly skipped.
