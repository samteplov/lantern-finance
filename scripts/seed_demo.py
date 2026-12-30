"""Fill an EMPTY database with a year of made-up demo data.

    docker compose run --rm app python scripts/seed_demo.py

For trying the app out, development and the README screenshots. Every name,
amount and institution is fictional. It refuses to run when the database
already has accounts, so it can't mix into real data. Deterministic: the same
day gives the same data.
"""
import asyncio
import random
import sys
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from dateutil.relativedelta import relativedelta  # noqa: E402
from sqlalchemy import func, select  # noqa: E402

from app.database import async_session_maker  # noqa: E402
from app.models import (  # noqa: E402
    Account, AccountType, BalanceSnapshot, Budget, Category, Holding, NetWorthHistory, PlanSettings,
    Property, PropertyTransaction, PropertyValueHistory, RecurringCashFlow, RetirementBalanceHistory,
    Transaction, TspFundPrice,
)
from app.models.property_transaction import RentalExpenseCategory  # noqa: E402
from app.services.categorizer import seed_default_categories  # noqa: E402
from app.services.rental_reporting import EXPENSE_CATEGORIES  # noqa: E402
from app.timeutils import local_today, utcnow  # noqa: E402

MONTHS = 13
D = Decimal
CENT = D("0.01")


def money(value) -> Decimal:
    return D(str(value)).quantize(CENT)


async def main() -> None:
    today = local_today()
    rng = random.Random(today.toordinal())
    async with async_session_maker() as db:
        if (await db.execute(select(func.count(Account.id)))).scalar():
            sys.exit("This database already has accounts: the demo seed only runs on an empty one.")
        await seed_default_categories(db)
        # Migration 026 creates these; a database built from the models (tests) lacks them.
        have = set((await db.execute(select(RentalExpenseCategory.name))).scalars())
        db.add_all(RentalExpenseCategory(name=name, normalized_name=name.casefold(),
                                         is_capital_improvement=name == "Capital improvements")
                   for name in EXPENSE_CATEGORIES if name not in have)
        cats = {c.name: c for c in (await db.execute(select(Category))).scalars()}

        def category(name, **flags):
            # Spending unless stated otherwise, as seed_default_categories does (C-13).
            flags.setdefault("include_in_income", False)
            if name not in cats:
                cats[name] = Category(name=name, **flags)
                db.add(cats[name])
            return cats[name]

        category("Housing", color="#7f74d6")
        category("Rent Income", color="#2f9e5f", include_in_income=True, include_in_spending=False,
                 include_in_real_estate_income=True)
        category("Rental Expenses", color="#c98a3a", include_in_real_estate_expense=True)
        category("TSP Contribution", color="#5b8fd6", include_in_spending=False,
                 investment_flow_type=Category.INVESTMENT_FLOW_CONTRIBUTION)
        category("Employer Match", color="#3fb6c6", include_in_spending=False,
                 investment_flow_type=Category.INVESTMENT_FLOW_EMPLOYER_MATCH)
        category("Brokerage Contribution", color="#4f7fb8", include_in_spending=False,
                 investment_flow_type=Category.INVESTMENT_FLOW_CONTRIBUTION)
        category("Coffee", color="#a0785a", parent_id=None)
        await db.flush()
        cats["Coffee"].parent_id = cats["Restaurants"].id

        def account(name, kind, institution, **kw):
            acct = Account(name=name, account_type=kind, institution=institution, last_synced_at=utcnow(),
                           last_balance_date=today, **kw)
            db.add(acct)
            return acct

        checking = account("Everyday Checking", AccountType.CHECKING, "Maple Credit Union")
        savings = account("High-Yield Savings", AccountType.SAVINGS, "Maple Credit Union")
        card = account("Rewards Visa", AccountType.CREDIT_CARD, "Summit Bank", is_asset=False,
                       payment_due_day=21, statement_close_day=26)
        brokerage = account("Brokerage", AccountType.INVESTMENT, "Harbor Investing", is_manual=True,
                            is_liquid=False)
        tsp = account("TSP", AccountType.INVESTMENT, "Thrift Savings Plan", is_manual=True, is_liquid=False,
                      is_retirement=True, contributions_from_paycheck=True)
        mortgage = account("Rental Mortgage", AccountType.LOAN, "Summit Bank", is_asset=False,
                           fixed_monthly_payment=D("1650"))
        car = account("Car Loan", AccountType.LOAN, "Maple Credit Union", is_asset=False,
                      fixed_monthly_payment=D("410"))
        await db.flush()

        n = 0
        txns: list[Transaction] = []

        def txn(acct, when, amount, description, cat):
            nonlocal n
            if when > today:
                return None
            n += 1
            row = Transaction(account_id=acct.id, simplefin_id=f"demo-{n}", date=when, amount=money(amount),
                              description=description, category_id=cats[cat].id if cat else None,
                              auto_categorized=True)
            txns.append(row)
            db.add(row)
            return row

        rent_rows, repair_rows = [], []
        first = (today.replace(day=1) - relativedelta(months=MONTHS - 1))
        for m in range(MONTHS):
            month = first + relativedelta(months=m)
            for day in (1, 15):
                txn(checking, month.replace(day=day), 3150, "PAYROLL DIRECT DEPOSIT", "Income")
                txn(tsp, month.replace(day=day), 420, "TSP contribution", "TSP Contribution")
                txn(tsp, month.replace(day=day), 210, "Agency matching", "Employer Match")
            rent_rows.append(txn(checking, month.replace(day=3), 2350, "Tenant rent - Oak St", "Rent Income"))
            txn(checking, month.replace(day=5), -1650, "SUMMIT BANK MORTGAGE", "Housing")
            txn(checking, month.replace(day=6), -410, "MAPLE CU AUTO LOAN", "Transportation")
            txn(checking, month.replace(day=8), -rng.randint(120, 190), "CITY ELECTRIC UTILITY", "Utilities")
            txn(checking, month.replace(day=9), -79.99, "XFINITY INTERNET", "Internet & Phone")
            # The checking side is a transfer, so the $500 counts once (user guide, step 4).
            txn(checking, month.replace(day=12), -500, "TRANSFER TO HARBOR INVESTING", None)
            txn(brokerage, month.replace(day=12), 500, "Deposit from checking", "Brokerage Contribution")
            txn(checking, month.replace(day=18), -142.50, "STATE FARM INSURANCE", "Insurance")
            for name, cost in (("NETFLIX.COM", 15.49), ("SPOTIFY USA", 11.99)):
                txn(card, month.replace(day=rng.randint(2, 27)), -cost, name, "Subscriptions")
            for _ in range(rng.randint(7, 10)):
                store = rng.choice(["TRADER JOE'S", "COSTCO WHSE", "SAFEWAY", "ALDI"])
                txn(card, month.replace(day=rng.randint(1, 28)), -rng.uniform(35, 180), store, "Groceries")
            for _ in range(rng.randint(4, 7)):
                place = rng.choice(["CHIPOTLE", "THAI GARDEN RESTAURANT", "PIZZA PALACE", "DOORDASH"])
                txn(card, month.replace(day=rng.randint(1, 28)), -rng.uniform(14, 85), place, "Restaurants")
            for _ in range(rng.randint(6, 12)):
                txn(card, month.replace(day=rng.randint(1, 28)), -rng.uniform(4, 7.5), "BLUE BOTTLE COFFEE", "Coffee")
            for _ in range(rng.randint(2, 4)):
                txn(card, month.replace(day=rng.randint(1, 28)), -rng.uniform(35, 65), "SHELL OIL", "Gas & Fuel")
            for _ in range(rng.randint(2, 5)):
                shop = rng.choice(["AMAZON MKTPLACE", "TARGET", "HOME DEPOT"])
                txn(card, month.replace(day=rng.randint(1, 28)), -rng.uniform(18, 240), shop, "Shopping")
            if rng.random() < 0.4:
                txn(card, month.replace(day=rng.randint(1, 28)), -rng.uniform(25, 160), "CVS PHARMACY", "Healthcare")
            if rng.random() < 0.35:
                repair_rows.append(txn(checking, month.replace(day=rng.randint(10, 25)), -rng.uniform(120, 650),
                                       "ACE PLUMBING & HEATING", "Rental Expenses"))
            txn(card, month.replace(day=22), rng.uniform(900, 1300), "PAYMENT THANK YOU", None)
            txn(checking, month.replace(day=22), -rng.uniform(900, 1300), "SUMMIT VISA AUTOPAY", None)
        for row in txns:
            if row.description in ("PAYMENT THANK YOU", "SUMMIT VISA AUTOPAY", "TRANSFER TO HARBOR INVESTING"):
                row.is_transfer = True
        txn(card, today, -23.18, "CORNER BAKERY", None)  # one uncategorized, for the Transactions page

        # Holdings and prices.
        holdings = [
            (brokerage, "VTI", "Vanguard Total Stock Market ETF", "yfinance", D("118.5"), D("24100"), D("296.40")),
            (brokerage, "VXUS", "Vanguard Total International Stock ETF", "yfinance", D("160"), D("9100"), D("66.85")),
            (brokerage, "BND", "Vanguard Total Bond Market ETF", "yfinance", D("95"), D("7000"), D("73.10")),
            (tsp, "C", "TSP C Fund", "tsp", D("1180.4122"), D("98000"), D("102.4518")),
            (tsp, "S", "TSP S Fund", "tsp", D("410.2210"), D("33000"), D("91.0277")),
            (tsp, "G", "TSP G Fund", "tsp", D("1520.0000"), D("27500"), D("19.0816")),
        ]
        for acct, ticker, name, source, shares, basis, price in holdings:
            db.add(Holding(account_id=acct.id, ticker=ticker, name=name, price_source=source, shares=shares,
                           cost_basis=basis, last_price=price, last_price_updated=utcnow()))
        for code, price in (("C", D("102.4518")), ("S", D("91.0277")), ("G", D("19.0816"))):
            for days in range(0, 400, 7):
                drift = D(str(1 - days / 400 * 0.18)) if code != "G" else D(str(1 - days / 400 * 0.045))
                db.add(TspFundPrice(date=today - timedelta(days=days), fund_code=code,
                                    price=(price * drift).quantize(D("0.0001"))))

        # Balance and net-worth history, weekly, growing toward today's values.
        end = {checking: D("8420.55"), savings: D("24150.00"), card: D("-1268.40"),
               brokerage: sum(s * p for a, _, _, _, s, _, p in holdings if a is brokerage).quantize(CENT),
               tsp: sum(s * p for a, _, _, _, s, _, p in holdings if a is tsp).quantize(CENT),
               mortgage: D("-268400.00"), car: D("-14300.00")}
        start_factor = {checking: 0.8, savings: 0.7, card: 0.9, brokerage: 0.72, tsp: 0.74,
                        mortgage: 1.025, car: 1.28}
        home_value_end, home_value_start = D("412000"), D("389000")
        weeks = list(range(0, MONTHS * 31, 7))
        for days in reversed(weeks):
            when = today - timedelta(days=days)
            progress = 1 - days / (MONTHS * 31)
            assets = liabilities = D("0")
            for acct, value in end.items():
                factor = start_factor[acct] + (1 - start_factor[acct]) * progress
                noise = 1 + rng.uniform(-0.015, 0.015) if acct in (brokerage, tsp) else 1
                balance = (value * D(str(factor * noise))).quantize(CENT) if days else value
                db.add(BalanceSnapshot(account_id=acct.id, date=when, balance=balance))
                if balance >= 0:
                    assets += balance
                elif acct is not mortgage:
                    liabilities += -balance
                if acct is tsp:
                    db.add(RetirementBalanceHistory(date=when, balance=balance))
            home = (home_value_start + (home_value_end - home_value_start) * D(str(progress))).quantize(CENT)
            mortgage_balance = -(end[mortgage] * D(str(start_factor[mortgage] + (1 - start_factor[mortgage]) * progress)))
            assets += home - mortgage_balance.quantize(CENT)
            db.add(NetWorthHistory(date=when, total_assets=assets.quantize(CENT),
                                   total_liabilities=liabilities.quantize(CENT),
                                   net_worth=(assets - liabilities).quantize(CENT)))

        rental = Property(name="Oak Street Rental", address="128 Oak St", city="Springfield", state="VA",
                          zip_code="22150", purchase_date=today - relativedelta(years=4, months=2),
                          purchase_price=D("355000"), initial_cash_invested=D("74000"),
                          current_value=home_value_end, value_last_updated=utcnow(),
                          loan_account_id=mortgage.id)
        db.add(rental)
        await db.flush()
        for months_back in range(0, MONTHS, 3):
            when = today - relativedelta(months=months_back)
            value = home_value_end - (home_value_end - home_value_start) * D(months_back) / D(MONTHS)
            db.add(PropertyValueHistory(property_id=rental.id, date=when, value=value.quantize(CENT)))
        for row in rent_rows:
            if row is not None:
                db.add(PropertyTransaction(transaction_id=row.id, property_id=rental.id))
        for row in repair_rows:
            if row is not None:
                db.add(PropertyTransaction(transaction_id=row.id, property_id=rental.id,
                                           expense_category="Maintenance & repairs"))

        for name, amount in (("Groceries", 650), ("Restaurants", 300), ("Shopping", 250), ("Gas & Fuel", 180),
                             ("Utilities", 200), ("Subscriptions", 40)):
            db.add(Budget(category_id=cats[name].id, monthly_amount=D(amount)))
        next_month = today.replace(day=1) + relativedelta(months=1)
        mid_month = today.replace(day=15) if today.day < 15 else next_month.replace(day=15)
        for name, amount, freq, when in (
            ("Paycheck (1st)", D("3150"), "monthly", next_month),
            ("Paycheck (15th)", D("3150"), "monthly", mid_month),
            ("Rent from Oak St", D("2350"), "monthly", (today.replace(day=1) + relativedelta(months=1)).replace(day=3)),
            ("Mortgage", D("-1650"), "monthly", (today.replace(day=1) + relativedelta(months=1)).replace(day=5)),
            ("Car loan", D("-410"), "monthly", (today.replace(day=1) + relativedelta(months=1)).replace(day=6)),
            ("Insurance", D("-142.50"), "monthly", (today.replace(day=1) + relativedelta(months=1)).replace(day=18)),
        ):
            db.add(RecurringCashFlow(account_id=checking.id, name=name, amount=amount, frequency=freq, next_date=when))
        db.add(PlanSettings())
        await db.commit()
        print(f"Demo data written: {n} transactions over {MONTHS} months, 7 accounts, 1 property.")


if __name__ == "__main__":
    asyncio.run(main())
