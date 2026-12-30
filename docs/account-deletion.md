# Deleting accounts (revision 027)

Accounts you no longer use can be permanently deleted from the account's detail
page (**Accounts → account → Delete Account → Review deletion…**). Disabling an
account is still the reversible option; deletion is for accounts you're sure you
won't need again.

## Checks before anything is deleted

The review page (`GET /accounts/{id}/delete`) lists every blocker. The delete
action (`POST /accounts/{id}/delete`) re-runs the same checks inside the delete
transaction, so a page left open can't bypass them.

| Check | Why |
|---|---|
| The account must be **disabled** | Disabled accounts are already excluded from every total, so you can confirm the dashboard and reports look right before deleting. |
| A SimpleFIN-linked account must be in **manual** mode | Sync turns disabled accounts back on if they're still in the feed. Manual mode stops sync touching it. |
| It must not be a property's **loan account** | `properties.loan_account_id` has no cascade; remove the loan link on the property first. |
| None of its transactions may be **linked to a rental property** | Deleting would remove them, and their uploaded receipts, from rental reports. Use **Merge** to move the history into the replacement account instead; its review page lists what moves before anything changes. |
| You must **type the account name** | Prevents deleting the wrong account by accident. Spelling and capitalization must match. Differences you can't see on screen are ignored: double spaces (some SimpleFIN names have them, and browsers display them as one), non-breaking or zero-width spaces, and leading or trailing spaces. |

Any refusal or error rolls back the whole transaction; nothing is partly deleted.

## What gets deleted

The review page shows exact counts for the account's transactions (with date
range, hand-set categories and hidden transactions), balance snapshots,
investment holdings, and recurring forecast items. All of them are deleted along
with the account in one transaction. A **Download this account's transactions
(CSV)** link (`/reports/export/transactions?account_id=...`) lets you keep a copy first.

## What changes afterward

- **Current totals don't change.** Net worth, dashboard, budgets, monthly and
  annual reports, investments, forecast, planning, and the transaction list
  already exclude disabled accounts.
- **Saved history doesn't change.** `net_worth_history` and
  `retirement_balance_history` hold stored daily totals, so past chart points keep
  what the account contributed at the time.
- **The CSV transaction export** includes disabled accounts, so it loses these rows.
- **Sync won't recreate it.** For SimpleFIN-linked accounts the app stores the
  SimpleFIN ID in `deleted_simplefin_accounts`; sync skips any feed account whose
  ID is listed there and that has no local account. Without this, the next sync
  would recreate the account and re-import its recent transactions without your
  edits.
- The app log records each deletion with its counts.

## Undoing a deletion

There is no undo in the app. To get the data back, restore a database backup
(see [operations → restore](operations.md#restore-database-from-backup)).

If you only want SimpleFIN to start importing a deleted account again (as a new,
empty account), remove its tombstone:

```sh
docker compose exec db psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" \
  -c "SELECT simplefin_id, account_name, deleted_at FROM deleted_simplefin_accounts;"
docker compose exec db psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" \
  -c "DELETE FROM deleted_simplefin_accounts WHERE simplefin_id = '<id>';"
```

## Deployment

Revision 027 only creates the new, empty `deleted_simplefin_accounts` table. It
doesn't change existing rows and needs no downtime. The normal update steps
(`alembic upgrade head` before starting `app` and `worker`) are enough. Run the
migration before the new worker starts, because sync reads the new table.

`downgrade()` drops the table. After a downgrade, sync would recreate any deleted
account that's still in the SimpleFIN feed.
