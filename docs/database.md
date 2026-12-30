# Database

PostgreSQL 16 in production (SQLite only in the test suite). The schema is
defined by the SQLAlchemy models in `app/models/` and created by the Alembic
migrations in `alembic/versions/` (`001` … `033`, numbered in order).

## Tables by area

| Area | Tables | Notes |
|---|---|---|
| Accounts and balances | `accounts`, `balance_snapshots`, `net_worth_history`, `retirement_balance_history`, `deleted_simplefin_accounts` | One balance snapshot per account per day (`uq_account_date`). `net_worth_history` has one row per day, rewritten by the daily snapshot and after each sync. A deleted SimpleFIN account leaves a tombstone so sync doesn't recreate it ([account-deletion.md](account-deletion.md)). |
| Transactions | `transactions` | Unique per `(account_id, simplefin_id)`. Sync never overwrites user edits (category, description, notes, hidden and transfer flags); `category_locked` keeps a hand-set category through rule re-runs ([sync-integrity-migration.md](sync-integrity-migration.md)). |
| Categories and rules | `categories`, `category_rules`, `budgets` | Categories carry the flags that decide every total (`include_in_income`, `include_in_spending`, the rental flags, `investment_flow_type`) and an optional parent; see [metrics.md](metrics.md). Budgets are monthly amounts per category. |
| Investments | `holdings`, `tsp_fund_prices` | Holdings in manual investment accounts, priced from Yahoo Finance or the TSP share-price CSV (one row per fund per day, `uq_tsp_fund_date`). |
| Real estate | `properties`, `property_value_history`, `property_transactions`, `property_receipts`, `rental_expense_categories` | Property values over time, transactions linked to a property, and receipt PDFs (stored in the database, max 10 MB each) ([rental-reporting.md](rental-reporting.md)). |
| Planning | `plan_settings`, `recurring_cash_flows` | The `/plan` projection's inputs and the forecast's recurring income and bills. |
| Settings | `app_settings` | Key/value pairs: the encrypted SimpleFIN access URL, the time zone, job status (`job_status:*`), the daily-jobs claim and similar. |

## Conventions

- **Money** is `Numeric(12, 2)` and `Decimal` in Python, never floats. Prices and
  shares use more decimal places. User input goes through `app/money.py`, which
  rejects NaN and infinity (Postgres would store them, and they break every sum).
- **Times** are naive UTC `DateTime` columns written with `app.timeutils.utcnow()`.
  Dates the user sees (transaction dates, "today") are in the household time zone
  set in Settings.
- **IDs** are UUIDs.
- **Secrets**: the only one stored is the SimpleFIN access URL, encrypted with
  `ENCRYPTION_KEY` (Fernet). Losing that key means reconnecting SimpleFIN; nothing
  else depends on it.

## Migrations

- Additive and data-preserving: new columns are nullable or have a server
  default, backfills are explicit, and nothing is dropped or renamed as a side
  effect. Every migration has a working `downgrade()`.
- CI upgrades to head, downgrades to base and upgrades again on PostgreSQL 16,
  and checks there's a single head.
- Create one with `docker compose run --rm -v "$PWD/alembic:/app/alembic" app alembic revision -m "describe change"`,
  then rename it to the next number and hand-edit it. Deploys run
  `alembic upgrade head` with the new image before the app starts
  ([operations.md](operations.md)).

## Diagram

Generated from the models by `python scripts/gen_erd.py`
(`tests/test_database_doc.py` fails when it's out of date). Lines are foreign
keys, labelled with the column.

<!-- BEGIN GENERATED ERD (scripts/gen_erd.py) -->
```mermaid
erDiagram
    accounts ||--o{ balance_snapshots : account_id
    categories ||--o{ budgets : category_id
    categories |o--o{ categories : parent_id
    categories ||--o{ category_rules : category_id
    accounts ||--o{ holdings : account_id
    accounts |o--o{ properties : loan_account_id
    property_transactions ||--o{ property_receipts : transaction_id
    properties ||--o{ property_transactions : property_id
    rental_expense_categories ||--o{ property_transactions : expense_category
    transactions ||--o{ property_transactions : transaction_id
    properties ||--o{ property_value_history : property_id
    accounts ||--o{ recurring_cash_flows : account_id
    accounts ||--o{ transactions : account_id
    categories |o--o{ transactions : category_id
    accounts {
        uuid id PK
        string simplefin_id "unique"
        string name
        string institution
        accounttype account_type
        bool is_asset
        bool is_active
        bool is_manual
        bool show_transactions
        bool is_liquid
        bool is_retirement
        bool contributions_from_paycheck
        assetclass asset_class
        datetime created_at
        datetime updated_at
        datetime last_synced_at
        date last_balance_date
        string last_sync_error
        string payment_url
        int payment_due_day
        int statement_close_day
        decimal fixed_monthly_payment
    }
    app_settings {
        uuid id PK
        string key "unique"
        string value
        datetime created_at
        datetime updated_at
    }
    balance_snapshots {
        uuid id PK
        uuid account_id FK
        date date
        decimal balance
        datetime created_at
    }
    budgets {
        uuid id PK
        uuid category_id FK "unique"
        decimal monthly_amount
        datetime created_at
        datetime updated_at
    }
    categories {
        uuid id PK
        string name
        uuid parent_id FK
        string color
        bool include_in_income
        bool include_in_spending
        string investment_flow_type
        bool include_in_real_estate_income
        bool include_in_real_estate_expense
        datetime created_at
    }
    category_rules {
        uuid id PK
        uuid category_id FK
        string pattern
        string match_type
        bool is_exclusion
        int priority
        datetime created_at
    }
    deleted_simplefin_accounts {
        uuid id PK
        string simplefin_id "unique"
        string account_name
        string institution
        datetime deleted_at
    }
    holdings {
        uuid id PK
        uuid account_id FK
        string ticker
        string price_source
        string holding_class
        string name
        decimal shares
        decimal cost_basis
        decimal cost_basis_per_share
        decimal last_price
        datetime last_price_updated
        datetime created_at
        datetime updated_at
    }
    net_worth_history {
        uuid id PK
        date date "unique"
        decimal total_assets
        decimal total_liabilities
        decimal net_worth
        datetime created_at
    }
    plan_settings {
        uuid id PK
        string name
        int projection_years
        decimal cash_return_rate
        decimal taxable_return_rate
        decimal retirement_return_rate
        decimal real_estate_return_rate
        decimal liability_interest_rate
        decimal mortgage_interest_rate
        decimal monthly_cash_contribution
        decimal monthly_taxable_contribution
        decimal monthly_retirement_contribution
        decimal monthly_employer_match
        decimal monthly_real_estate_contribution
        decimal monthly_liability_payment
        decimal monthly_mortgage_payment
        datetime created_at
        datetime updated_at
    }
    properties {
        uuid id PK
        string name
        string address
        string city
        string state
        string zip_code
        date purchase_date
        decimal purchase_price
        decimal initial_cash_invested
        decimal current_value
        datetime value_last_updated
        decimal ownership_percent
        string zillow_url
        string zillow_zpid
        uuid loan_account_id FK
        bool is_active
        datetime created_at
        datetime updated_at
    }
    property_receipts {
        uuid id PK
        uuid transaction_id FK
        string filename
        bytes content
    }
    property_transactions {
        uuid transaction_id PK,FK
        uuid property_id FK
        string expense_category FK
    }
    property_value_history {
        uuid id PK
        uuid property_id FK
        date date
        decimal value
        string source
        datetime created_at
    }
    recurring_cash_flows {
        uuid id PK
        uuid account_id FK
        string name
        decimal amount
        string frequency
        date next_date
        bool active
        datetime created_at
        datetime updated_at
    }
    rental_expense_categories {
        string name PK
        string normalized_name "unique"
        bool is_capital_improvement
    }
    retirement_balance_history {
        uuid id PK
        date date "unique"
        decimal balance
        datetime created_at
    }
    transactions {
        uuid id PK
        uuid account_id FK
        string simplefin_id
        date date
        decimal amount
        string description
        string clean_description
        string notes
        uuid category_id FK
        bool is_transfer
        bool is_hidden
        bool auto_categorized
        bool category_locked
        datetime created_at
    }
    tsp_fund_prices {
        uuid id PK
        date date
        string fund_code
        decimal price
        datetime created_at
    }
```
<!-- END GENERATED ERD -->
