"""ROADMAP C-7 and C-17 (approved 12-27): the /plan projection.

C-7: mortgages get their own payment and rate. The payment pays down the
property-linked loans (one total), property value grows at the appreciation
rate, and equity is value minus the remaining mortgage. Before, the single debt
payment went only to the other debts and equity grew at the appreciation rate
with the mortgage never paid down.

C-17: returns compound to the yearly rate entered (7% is 7%/yr, not 7.23%);
loan APRs stay APR/12.
"""
from decimal import Decimal as D

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.database import Base
from app.models import Account, AccountType, PlanSettings, Property
from app.services.planning import PlanningService, monthly_growth_rate, monthly_interest_rate

ZERO_START = {"cash": D(0), "taxable": D(0), "retirement": D(0), "real_estate_equity": D(0),
              "real_estate_value": D(0), "mortgage_balance": D(0), "liabilities": D(0), "net_worth": D(0)}


def plan(**overrides):
    values = dict(name="Test", projection_years=1, cash_return_rate=D(0), taxable_return_rate=D(0),
                  retirement_return_rate=D(0), real_estate_return_rate=D(0), liability_interest_rate=D(0),
                  mortgage_interest_rate=D(0), monthly_cash_contribution=D(0), monthly_taxable_contribution=D(0),
                  monthly_retirement_contribution=D(0), monthly_employer_match=D(0),
                  monthly_real_estate_contribution=D(0), monthly_liability_payment=D(0),
                  monthly_mortgage_payment=D(0))
    values.update(overrides)
    return PlanSettings(**values)


async def project(monkeypatch, settings, **start):
    service = PlanningService(db=None)

    async def fake_start():
        return {**ZERO_START, **start}

    monkeypatch.setattr(service, "get_starting_snapshot", fake_start)
    return await service.build_projection(settings)


def amortized(balance, apr, payment, months):
    i = apr / 100 / 12
    return balance * (1 + i) ** months - payment * ((1 + i) ** months - 1) / i


def test_rates():
    assert abs(float((1 + monthly_growth_rate(D(7))) ** 12) - 1.07) < 1e-12
    assert monthly_interest_rate(D(6)) == D("0.005")
    assert monthly_growth_rate(D(-100)) == D(-1)


async def test_returns_compound_to_the_yearly_rate(monkeypatch):
    result = await project(monkeypatch, plan(cash_return_rate=D(7), taxable_return_rate=D(7)),
                           cash=D(100000), taxable=D(100000))
    end = result["ending_snapshot"]
    assert abs(end["cash"] - D(107000)) < D("0.01")  # was 107,229 at 7%/12
    assert abs(end["taxable"] - D(107000)) < D("0.01")


async def test_mortgage_is_paid_down_and_equity_follows_value(monkeypatch):
    # The reviewer's example: home 400k, mortgage 300k at 6.5%/30y (P&I 1,896.20).
    settings = plan(projection_years=10, real_estate_return_rate=D(3), mortgage_interest_rate=D("6.5"),
                    monthly_mortgage_payment=D("1896.20"))
    result = await project(monkeypatch, settings, real_estate_value=D(400000), mortgage_balance=D(300000),
                           real_estate_equity=D(100000))
    end = result["ending_snapshot"]
    expected_mortgage = amortized(300000, 6.5, 1896.20, 120)
    expected_value = 400000 * 1.03 ** 10
    assert abs(float(end["mortgage_balance"]) - expected_mortgage) < 1
    assert abs(float(end["real_estate_equity"]) - (expected_value - expected_mortgage)) < 1
    assert 283000 < float(end["real_estate_equity"]) < 283500  # was 134.9k
    assert end["liabilities"] == 0  # the mortgage isn't an "other debt"
    assert result["yearly_rows"][0]["real_estate_equity"] == D(100000)  # starts at today's equity


async def test_a_part_owned_property_amortizes_the_whole_loan(monkeypatch):
    # 50% owned: the full 300k loan is paid with the full payment; equity takes half.
    settings = plan(projection_years=10, mortgage_interest_rate=D("6.5"), monthly_mortgage_payment=D("1896.20"))
    result = await project(monkeypatch, settings, real_estate_value=D(200000), mortgage_balance=D(150000),
                           mortgage_full_balance=D(300000), real_estate_equity=D(50000))
    end = result["ending_snapshot"]
    full_left = amortized(300000, 6.5, 1896.20, 120)
    assert abs(float(end["mortgage_balance"]) - full_left / 2) < 1  # ~127k, not paid off in 8.6 years
    assert abs(float(end["real_estate_equity"]) - (200000 - full_left / 2)) < 1


async def test_a_payment_below_the_interest_is_flagged(monkeypatch):
    result = await project(monkeypatch, plan(mortgage_interest_rate=D(6), monthly_mortgage_payment=D(100)),
                           real_estate_value=D(400000), mortgage_balance=D(300000), real_estate_equity=D(100000))
    assert result["summary"]["mortgage_grows"] is True
    assert result["ending_snapshot"]["mortgage_balance"] > D(300000)
    ok = await project(monkeypatch, plan(mortgage_interest_rate=D(6), monthly_mortgage_payment=D(2000)),
                       real_estate_value=D(400000), mortgage_balance=D(300000), real_estate_equity=D(100000))
    assert ok["summary"]["mortgage_grows"] is False


async def test_the_payment_share_of_an_unvalued_propertys_loan_is_left_out(monkeypatch):
    # Two loans, 200k on a valued property and 100k on one without a value; the
    # 3,000 entered covers both, so the projected 200k gets 2/3 of it.
    settings = plan(monthly_mortgage_payment=D(3000))
    result = await project(monkeypatch, settings, real_estate_value=D(400000), mortgage_balance=D(200000),
                           mortgage_full_balance=D(200000), all_mortgages_full_balance=D(300000),
                           real_estate_equity=D(200000))
    assert result["ending_snapshot"]["mortgage_balance"] == D(176000)  # 200k - 12 x 2,000


async def test_a_nan_rate_saved_before_validation_does_not_crash(monkeypatch):
    result = await project(monkeypatch, plan(cash_return_rate=D("NaN"), liability_interest_rate=D("NaN")),
                           cash=D(1000), liabilities=D(500))
    assert result["ending_snapshot"]["cash"] == D(1000)


async def test_no_mortgage_payment_holds_the_loan_flat(monkeypatch):
    result = await project(monkeypatch, plan(real_estate_return_rate=D(3), mortgage_interest_rate=D(6)),
                           real_estate_value=D(400000), mortgage_balance=D(300000), real_estate_equity=D(100000))
    end = result["ending_snapshot"]
    assert end["mortgage_balance"] == D(300000)
    assert abs(end["real_estate_equity"] - D(112000)) < D("0.01")  # 100k + 3% of the 400k value


async def test_other_debt_payment_pays_only_other_debt(monkeypatch):
    result = await project(monkeypatch, plan(monthly_liability_payment=D(500), monthly_mortgage_payment=D(1000)),
                           liabilities=D(10000), real_estate_value=D(400000), mortgage_balance=D(300000),
                           real_estate_equity=D(100000))
    end = result["ending_snapshot"]
    assert end["liabilities"] == D(4000)
    assert end["mortgage_balance"] == D(288000)
    assert end["real_estate_equity"] == D(112000)


async def test_extra_principal_beyond_payoff_stays_in_equity(monkeypatch):
    result = await project(monkeypatch, plan(monthly_real_estate_contribution=D(1000)),
                           real_estate_value=D(100000), mortgage_balance=D(5000), real_estate_equity=D(95000))
    end = result["ending_snapshot"]
    assert end["mortgage_balance"] == 0
    assert end["real_estate_equity"] == D(107000)  # 95k + 12 x 1k, as before when there's no loan


async def test_a_property_without_a_loan_still_gets_contributions(monkeypatch):
    result = await project(monkeypatch, plan(monthly_real_estate_contribution=D(100)),
                           real_estate_value=D(200000), real_estate_equity=D(200000))
    assert result["ending_snapshot"]["real_estate_equity"] == D(201200)


@pytest.fixture
async def db(tmp_path):
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path}/plan.db")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    async with async_sessionmaker(engine, expire_on_commit=False)() as session:
        yield session
    await engine.dispose()


async def test_defaults_split_mortgage_and_other_payments(db):
    mortgage = Account(name="Mortgage", account_type=AccountType.LOAN, is_asset=False,
                       fixed_monthly_payment=D("2100.00"))
    car = Account(name="Car", account_type=AccountType.LOAN, is_asset=False, fixed_monthly_payment=D("400.00"))
    db.add_all([mortgage, car])
    await db.flush()
    db.add(Property(name="Home", address="1 Main", city="X", state="VA", zip_code="1",
                    current_value=D(400000), loan_account_id=mortgage.id))
    await db.commit()
    service = PlanningService(db)
    assert await service.get_default_monthly_liability_payment() == D("400.00")
    assert await service.get_default_monthly_liability_payment(mortgages=True) == D("2100.00")
    settings = await service.get_or_create_plan_settings()
    assert (settings.monthly_liability_payment, settings.monthly_mortgage_payment) == (D("400.00"), D("2100.00"))


async def test_an_old_form_without_the_mortgage_fields_keeps_them(db):
    settings = PlanSettings(name="Mine", monthly_mortgage_payment=D(1500), mortgage_interest_rate=D("6.25"))
    db.add(settings)
    await db.commit()
    form = {"name": "Mine", "projection_years": "5", "cash_return_rate": "3", "taxable_return_rate": "7",
            "retirement_return_rate": "7", "real_estate_return_rate": "3", "liability_interest_rate": "5",
            "monthly_cash_contribution": "0", "monthly_taxable_contribution": "0",
            "monthly_retirement_contribution": "0", "monthly_employer_match": "0",
            "monthly_real_estate_contribution": "0", "monthly_liability_payment": "4999.86"}
    await PlanningService(db).update_plan_settings(settings, form)
    stored = await db.scalar(select(PlanSettings))
    assert stored.monthly_mortgage_payment == D("1500.00")
    assert stored.mortgage_interest_rate == D("6.25")
    await PlanningService(db).update_plan_settings(
        settings, {**form, "monthly_mortgage_payment": "2,000", "mortgage_interest_rate": "6.5"})
    stored = await db.scalar(select(PlanSettings))
    assert (stored.monthly_mortgage_payment, stored.mortgage_interest_rate) == (D("2000.00"), D("6.50"))


async def test_starting_snapshot_reports_the_mortgage(db):
    mortgage = Account(name="Mortgage", account_type=AccountType.LOAN, is_asset=False)
    db.add(mortgage)
    await db.flush()
    from datetime import date

    from app.models import BalanceSnapshot
    db.add(BalanceSnapshot(account_id=mortgage.id, date=date(2026, 12, 1), balance=D("-300000")))
    db.add(Property(name="Home", address="1 Main", city="X", state="VA", zip_code="1",
                    current_value=D(400000), ownership_percent=D(50), loan_account_id=mortgage.id))
    await db.commit()
    start = await PlanningService(db).get_starting_snapshot()
    assert start["mortgage_balance"] == D(150000)  # ownership-adjusted
    assert start["mortgage_full_balance"] == D(300000)
    assert start["real_estate_value"] == D(200000)
    assert start["real_estate_equity"] == D(50000)
    assert start["liabilities"] == 0


async def test_a_loan_on_a_property_without_a_value_still_counts(db):
    """C-11: equity is value - loan everywhere, as on the dashboard: a property
    with no value entered owes its loan (equity -100k), and paying it down adds
    equity back. It used to drop out of /plan, overstating net worth by 100k."""
    from datetime import date

    from app.models import BalanceSnapshot
    mortgage = Account(name="Mortgage", account_type=AccountType.LOAN, is_asset=False)
    db.add(mortgage)
    await db.flush()
    db.add(BalanceSnapshot(account_id=mortgage.id, date=date(2026, 12, 1), balance=D("-100000")))
    db.add(Property(name="Lot", address="2 Main", city="X", state="VA", zip_code="1",
                    current_value=None, loan_account_id=mortgage.id))
    await db.commit()
    service = PlanningService(db)
    start = await service.get_starting_snapshot()
    assert start["real_estate_equity"] == D(-100000)
    assert start["mortgage_balance"] == start["mortgage_full_balance"] == D(100000)
    result = await service.build_projection(plan(monthly_mortgage_payment=D(1000)))
    assert result["ending_snapshot"]["real_estate_equity"] == D(-88000)  # 12 x 1,000 paid, 0% rate

