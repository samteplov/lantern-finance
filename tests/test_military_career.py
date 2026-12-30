from copy import deepcopy
from decimal import Decimal
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app.services.military_career import brs_match, compare, project
from app.services.military_career_inputs import CareerInputs, defaults


@pytest.fixture
def payload():
    data = defaults("2026-01-01", {})
    data["version"] = 1
    data["military"]["pay_mode"] = "manual"
    data["profile"].update(branch="Army", component="Active duty", age=38, service_years=19,
                           retirement_system="BRS", filing_status="Single", horizon_age=41)
    data["military"].update(basic_pay=10000, historical_basic_pay=10000, tsp_pct=0)
    for key in ("inflation", "pay_growth", "pension_cola", "health_growth", "liquid_return", "retirement_return",
                "payroll_tax", "military_tax", "civilian_tax", "pension_tax", "limit_growth"):
        data["assumptions"][key] = 0
    for s in data["scenarios"]:
        s.update(exit_years=1, spending=0, civilian_spending=0, health_active=0, health_civilian=0, health_medicare=0)
    data["scenarios"][1]["exit_years"] = 0
    return data


def run(data, index=0):
    parsed = CareerInputs.model_validate(data)
    return project(parsed, parsed.scenarios[index])


@pytest.mark.parametrize("system,monthly", [("BRS", 4000), ("High-36", 5000)])
def test_pension_uses_basic_pay_and_starts_after_retirement(payload, system, monthly):
    payload["profile"]["retirement_system"] = system
    payload["military"].update(bah=5000, bas=500, special_pay=1000)
    result = run(payload)
    assert result["months"][11]["flow"]["pension"] == 0
    assert result["months"][12]["flow"]["pension"] == monthly
    assert result["months"][12]["flow"]["allowances"] == 0
    assert run(payload, 1)["pension_at_retirement"] == 0


def test_high36_includes_partial_promotion_history(payload):
    payload["military"].update(promotion_years=0, promotion_raise=20)
    # 12 months at 12k + 24 months at 10k, times 40%.
    assert run(payload)["pension_at_retirement"] == pytest.approx(4266.67)


def test_allowances_are_tax_free_and_not_a_second_tax_credit(payload):
    payload["assumptions"].update(military_tax=20, payroll_tax=5)
    payload["military"].update(bah=2000, bas=300)
    first = run(payload)["months"][0]["flow"]
    assert first["tax"] == 2500
    assert first["surplus"] == 9800


@pytest.mark.parametrize("contribution,expected", [(0, 0), (20, 20), (30, 30), (40, 35), (50, 40), (100, 40)])
def test_brs_matching_tiers(contribution, expected):
    assert brs_match(Decimal(1000), Decimal(contribution)) == expected


def test_no_matching_after_26_years(payload):
    payload["profile"].update(age=46, service_years=26, horizon_age=49)
    payload["scenarios"][1]["path"] = "Active retirement"
    payload["military"]["tsp_pct"] = 5
    assert run(payload)["months"][0]["flow"]["employer"] == 0


def test_shared_annual_cap_across_civilian_transition(payload):
    payload["scenarios"][1].update(exit_years=.5, salary=120000, civilian_contribution_pct=100)
    payload["military"]["tsp_pct"] = 100
    payload["assumptions"].update(contribution_limit=15000, contributed_ytd=5000)
    rows = run(payload, 1)["months"]
    assert sum(row["flow"]["employee"] for row in rows[:12]) == 10000
    assert sum(row["flow"]["employee"] for row in rows[12:24]) == 15000


def test_bonus_once_only_when_obligation_completed(payload):
    payload["military"].update(bonus=10000, bonus_years=.5, bonus_obligation=.5)
    assert sum(r["flow"]["bonus"] for r in run(payload)["months"]) == 10000
    assert sum(r["flow"]["bonus"] for r in run(payload, 1)["months"]) == 0
    payload["military"]["bonus_obligation"] = 1
    assert sum(r["flow"]["bonus"] for r in run(payload)["months"]) == 0


def test_pension_can_coexist_with_civilian_salary(payload):
    payload["scenarios"][0].update(salary=120000, salary_growth=0, gap_months=3)
    rows = run(payload)["months"]
    assert rows[12]["flow"]["pension"] == 4000
    assert rows[12]["flow"]["earnings"] == 0
    assert rows[15]["flow"]["earnings"] == 10000


def test_unfunded_expenses_do_not_create_negative_cash_or_silent_loans(payload):
    payload["baseline"].update(liquid=1000, retirement=10000)
    payload["scenarios"][1]["civilian_spending"] = 2000
    first = run(payload, 1)["months"][0]
    assert first["flow"]["shortfall"] == 1000
    assert first["nominal"]["liquid"] == 0
    assert first["nominal"]["debt"] == 0
    assert first["nominal"]["traditional"] == 10000


def test_taxed_retirement_withdrawal_funds_net_spending(payload):
    payload["profile"].update(age=60, horizon_age=63)
    payload["baseline"].update(retirement=10000)
    payload["scenarios"][1]["civilian_spending"] = 800
    payload["assumptions"]["pension_tax"] = 20
    row = run(payload, 1)["months"][0]
    assert row["flow"]["withdrawals"] == 1000
    assert row["flow"]["tax"] == 200
    assert row["flow"]["surplus"] == -1000
    assert row["nominal"]["traditional"] == 9000
    assert row["flow"]["shortfall"] == 0


def test_debt_payment_reduces_both_cash_and_liability(payload):
    payload["baseline"].update(liquid=10000, debt=1000, debt_payment=300, debt_apr=0)
    row = run(payload, 1)["months"][0]
    assert row["nominal"]["net_worth"] == 9000
    assert row["nominal"]["debt"] == 700
    assert row["nominal"]["liquid"] == 9700


def test_reserve_manual_pension_does_not_start_on_exit(payload):
    payload["profile"].update(age=58, horizon_age=62)
    payload["scenarios"][1].update(path="Guard/Reserve", reserve_end_age=59, reserve_pension_age=60, reserve_pension=1500)
    rows = run(payload, 1)["months"]
    assert rows[23]["flow"]["pension"] == 0
    assert rows[24]["flow"]["pension"] == 1500


def test_identical_paths_same_results_and_yearly_reconciles(payload):
    payload["scenarios"][1] = deepcopy(payload["scenarios"][0])
    payload["scenarios"][1]["name"] = "Same assumptions"
    result = compare(CareerInputs.model_validate(payload))
    assert result["scenarios"][0]["rows"] == result["scenarios"][1]["rows"]
    scenario = result["scenarios"][0]
    assert scenario["rows"][1]["flow"]["surplus"] == sum(m["flow"]["surplus"] for m in scenario["months"][:12])
    assert scenario["rows"][-1]["nominal"] == scenario["months"][-1]["nominal"]


def test_real_dollars_use_compounding_inflation(payload):
    payload["assumptions"]["inflation"] = 10
    row = run(payload)["rows"][1]
    assert row["real"]["net_worth"] == pytest.approx(row["nominal"]["net_worth"] / 1.1, abs=.01)


@pytest.mark.parametrize("key,value", [("basic_pay", "NaN"), ("tsp_pct", -1), ("bonus", "Infinity")])
def test_invalid_numeric_inputs_rejected(payload, key, value):
    payload["military"][key] = value
    with pytest.raises(ValidationError):
        CareerInputs.model_validate(payload)


def test_bad_retirement_and_obligation_dates_rejected(payload):
    payload["scenarios"][0]["exit_years"] = .5
    with pytest.raises(ValidationError, match="20 creditable"):
        CareerInputs.model_validate(payload)
    payload["scenarios"][0]["exit_years"] = 1
    payload["military"]["commitment_years"] = 2
    with pytest.raises(ValidationError, match="obligation"):
        CareerInputs.model_validate(payload)


@pytest.fixture
def client():
    from app.routers.military_career import router
    app = FastAPI()
    app.include_router(router)
    return TestClient(app)


def test_calculation_endpoint_and_validation(client, payload):
    response = client.post("/military-career/calculate", json=payload)
    assert response.status_code == 200
    assert len(response.json()["scenarios"]) == 2
    payload["profile"]["age"] = None
    assert client.post("/military-career/calculate", json=payload).status_code == 422


def test_saved_comparison_is_versioned_and_upserted(client, payload):
    from app.database import get_db
    db = SimpleNamespace(execute=AsyncMock(), commit=AsyncMock())
    client.app.dependency_overrides[get_db] = lambda: db
    response = client.put("/military-career/saved/00000000-0000-4000-8000-000000000001", json=payload)
    assert response.status_code == 200
    stmt = db.execute.call_args.args[0]
    assert "ON CONFLICT" in str(stmt)
    saved = json.loads(stmt.compile().params["value"])
    assert saved["version"] == 1 and saved["as_of"] == payload["as_of"]
    assert saved["baseline"]["liquid"] == "0"
    db.commit.assert_awaited_once()


def test_page_renders_fields_and_escapes_names(client, monkeypatch):
    from app.database import get_db
    from app.routers import military_career
    client.app.dependency_overrides[get_db] = lambda: None
    monkeypatch.setattr(military_career, "starting_balances", AsyncMock(return_value={
        "as_of": "2026-01-01", "values": {}, "accounts": [{"name": "</script><script>alert(1)</script>", "date": None, "manual": False}],
    }))
    response = client.get("/military-career/")
    assert response.status_code == 200
    assert "Military Career" in response.text
    assert "</script><script>alert(1)</script>" not in response.text
    assert "military-career.js" in response.text


def test_pension_summary_when_retiring_at_projection_end(payload):
    payload["profile"]["horizon_age"] = 39
    result = run(payload)
    assert result["pension_at_retirement"] == 4000
    assert result["pension_start_age"] == 39
    assert sum(row["flow"]["pension"] for row in result["months"]) == 0


def test_traditional_contribution_does_not_reduce_payroll_tax(payload):
    payload["military"]["tsp_pct"] = 10
    payload["assumptions"].update(military_tax=20, payroll_tax=5)
    flow = run(payload)["months"][0]["flow"]
    assert flow["employee"] == 1000
    assert flow["tax"] == 2300  # 9000 * .2 + 10000 * .05


def test_automatic_contributions_vest_after_two_years(payload):
    payload["profile"].update(age=22, service_years=1, horizon_age=42)
    payload["scenarios"][0]["exit_years"] = 19
    payload["scenarios"][1].update(exit_years=.5)
    left = run(payload, 1)
    assert left["rows"][-1]["nominal"]["traditional"] == 0
    stayed = run(payload)
    assert stayed["months"][11]["nominal"]["traditional"] == 0
    assert stayed["months"][12]["nominal"]["traditional"] == 1300


def test_saved_load_and_missing_comparison(client, payload):
    from app.database import get_db
    row = SimpleNamespace(value=json.dumps(payload))
    result = SimpleNamespace(scalar_one_or_none=lambda: row)
    db = SimpleNamespace(execute=AsyncMock(return_value=result))
    client.app.dependency_overrides[get_db] = lambda: db
    url = "/military-career/saved/00000000-0000-4000-8000-000000000001"
    assert client.get(url).json() == payload
    result.scalar_one_or_none = lambda: None
    assert client.get(url).status_code == 404


def test_authentication_and_origin_checks_protect_career_routes(monkeypatch):
    from app.config import Settings
    from cryptography.fernet import Fernet
    settings = Settings(_env_file=None, secret_key="test-secret-only", encryption_key=Fernet.generate_key().decode(),
                        auth_enabled=True, auth_password="test-password-only")
    monkeypatch.setattr("app.config.get_settings", lambda: settings)
    from app import main
    monkeypatch.setattr(main, "settings", settings)
    test_client = TestClient(main.app)
    response = test_client.get("/military-career/", follow_redirects=False)
    assert response.status_code == 302
    assert response.headers["location"].startswith("/login")
    assert test_client.post("/military-career/calculate", json={}).status_code == 403
    assert test_client.put("/military-career/saved/00000000-0000-4000-8000-000000000001", json={},
                           headers={"Origin": "https://untrusted.example"}).status_code == 403


@pytest.fixture
def table_payload(payload):
    payload["version"] = 2
    payload["profile"].update(rank="O-3", age=30, service_years=8, horizon_age=52)
    payload["military"]["pay_mode"] = "table"
    payload["scenarios"][0].update(exit_years=12, promotions=[
        {"grade": "O-4", "service_years": 10}, {"grade": "O-5", "service_years": 16}])
    return payload


@pytest.mark.parametrize("grade,years,expected", [
    ("O-3", "7.99", "7737.00"), ("O-3", "8", "8125.50"),
    ("O-4", "10", "9420.00"), ("O-5", "20", "12032.70"),
    ("E-1", "0", "2225.70"), ("E-1", "0.34", "2407.20"),
    ("E-5", "4", "3946.80"), ("E-9", "40", "10729.20"),
    ("W-1", "0", "4056.60"), ("W-5", "20", "10169.70"),
    ("O-3E", "18", "9609.60"), ("O-6", "40", "15408.30"),
    ("O-10", "40", "18999.90"), ("O-3", "55", "9004.20"),
])
def test_official_pay_table_values_and_boundaries(grade, years, expected):
    from app.services.military_pay import basic_pay
    assert basic_pay(grade, Decimal(years)) == Decimal(expected)


@pytest.mark.parametrize("grade,years", [("E-9", "4"), ("W-5", "10"), ("O-1E", "2"), ("unknown", "10")])
def test_unpublished_combinations_are_not_silently_zero(grade, years):
    from app.services.military_pay import basic_pay
    with pytest.raises(ValueError):
        basic_pay(grade, Decimal(years))


def test_multiple_promotions_apply_to_earnings_and_high36(table_payload):
    rows = run(table_payload)["months"]
    assert rows[23]["grade"] == "O-3"
    assert rows[24]["grade"] == "O-4"
    assert rows[24]["flow"]["earnings"] == 9420
    assert rows[96]["grade"] == "O-5"
    assert rows[96]["nominal"]["basic_pay"] == 11391.30
    assert rows[144]["flow"]["earnings"] == 0
    # Last three years: 12 months O-5 over 16, 24 months O-5 over 18.
    assert run(table_payload)["pension_at_retirement"] == pytest.approx((11391.30 + 2 * 11713.80) / 3 * .4, abs=.01)


def test_faster_promotion_increases_earnings_pension_and_wealth(table_payload):
    fast = run(table_payload)
    table_payload["scenarios"][0]["promotions"][1]["service_years"] = 19
    slow = run(table_payload)
    assert fast["pension_at_retirement"] > slow["pension_at_retirement"]
    assert fast["rows"][-1]["nominal"]["net_worth"] > slow["rows"][-1]["nominal"]["net_worth"]


def test_table_raises_apply_in_january_without_double_counting_longevity(table_payload):
    table_payload["as_of"] = "2026-12-01"
    table_payload["assumptions"]["pay_growth"] = 3
    rows = run(table_payload)["months"]
    assert rows[0]["flow"]["earnings"] == 8125.50
    assert rows[1]["flow"]["earnings"] == pytest.approx(8125.50 * 1.03, abs=.01)
    table_payload["as_of"] = "2027-01-01"
    assert run(table_payload)["months"][0]["flow"]["earnings"] == pytest.approx(8125.50 * 1.03, abs=.01)


def test_pay_service_credit_can_differ_from_retirement_credit(table_payload):
    table_payload["profile"]["pay_service_years"] = 12
    table_payload["military"]["historical_basic_pay"] = 0
    table_payload["scenarios"][0]["promotions"] = []
    assert run(table_payload)["months"][0]["flow"]["earnings"] == 8788.20
    assert run(table_payload)["pension_at_retirement"] == pytest.approx(9004.20 * .4, abs=.01)


def test_longevity_changes_without_promotion_and_stops_at_separation(table_payload):
    table_payload["scenarios"][0]["promotions"] = []
    rows = run(table_payload)["months"]
    assert rows[23]["nominal"]["basic_pay"] == 8125.50
    assert rows[24]["nominal"]["basic_pay"] == 8375.70
    assert rows[144]["nominal"]["basic_pay"] == 0


def test_promotion_after_departure_cannot_inflate_high36(table_payload):
    table_payload["scenarios"][0]["promotions"] = []
    original = run(table_payload)
    table_payload["scenarios"][0]["promotions"] = [{"grade": "O-4", "service_years": 20}]
    assert run(table_payload)["pension_at_retirement"] == original["pension_at_retirement"]


def test_monthly_promotion_rounding_does_not_use_an_unpublished_earlier_cell(table_payload):
    table_payload["profile"].update(rank="E-7", pay_service_years=5.06)
    table_payload["scenarios"][0]["promotions"] = [{"grade": "E-8", "service_years": 8}]
    rows = run(table_payload)["months"]
    assert rows[35]["grade"] == "E-7"
    assert rows[36]["grade"] == "E-8"


@pytest.mark.parametrize("schedule", [
    [{"grade": "O-4", "service_years": 7}],
    [{"grade": "O-4", "service_years": 10}, {"grade": "O-5", "service_years": 10}],
    [{"grade": "O-4", "service_years": 12}, {"grade": "O-5", "service_years": 10}],
    [{"grade": "O-3", "service_years": 12}],
])
def test_invalid_promotion_schedules_rejected(table_payload, schedule):
    table_payload["scenarios"][0]["promotions"] = schedule
    with pytest.raises(ValidationError):
        CareerInputs.model_validate(table_payload)


def test_manual_saved_comparisons_do_not_silently_switch_to_tables(payload):
    before = run(payload)
    del payload["military"]["pay_mode"]
    del payload["profile"]["pay_service_years"]
    for s in payload["scenarios"]:
        del s["promotions"]
    assert run(payload) == before


def test_table_does_not_add_legacy_percentage_promotion(table_payload):
    before = run(table_payload)
    table_payload["military"].update(basic_pay=1, promotion_raise=99, promotion_years=0)
    assert run(table_payload) == before


def test_near_term_pension_history_warning_and_override(table_payload):
    table_payload["profile"].update(service_years=19, age=40)
    table_payload["military"]["historical_basic_pay"] = 0
    table_payload["scenarios"][0].update(exit_years=1, promotions=[])
    assert any("estimated prior-pay" in warning for warning in run(table_payload)["warnings"])
    table_payload["scenarios"][0]["high36_override"] = 10000
    assert run(table_payload)["pension_at_retirement"] == 4000
    assert not any("estimated prior-pay" in warning for warning in run(table_payload)["warnings"])


def test_api_round_trips_table_mode_and_promotions(client, table_payload):
    response = client.post("/military-career/calculate", json=table_payload)
    assert response.status_code == 200
    assert response.json()["pay_mode"] == "table"
    assert response.json()["scenarios"][0]["months"][24]["grade"] == "O-4"


def test_e1_recruit_rate_uses_active_credit_separately_from_pay_longevity():
    from app.services.military_pay import basic_pay
    assert basic_pay("E-1", Decimal("2"), Decimal(".1")) == Decimal("2225.70")


def test_saved_table_comparison_contains_promotion_timeline(client, table_payload):
    from app.database import get_db
    db = SimpleNamespace(execute=AsyncMock(), commit=AsyncMock())
    client.app.dependency_overrides[get_db] = lambda: db
    response = client.put("/military-career/saved/00000000-0000-4000-8000-000000000002", json=table_payload)
    assert response.status_code == 200
    saved = json.loads(db.execute.call_args.args[0].compile().params["value"])
    assert saved["version"] == 2 and saved["pay_table_year"] == 2026
    assert saved["scenarios"][0]["promotions"] == [{"grade": "O-4", "service_years": "10"}, {"grade": "O-5", "service_years": "16"}]


def test_brokerage_transfer_does_not_create_wealth_or_tax_deduction(payload):
    payload['assumptions'].update(brokerage_return=0, military_tax=20)
    payload['military'].update(tsp_pct=5, bah=2000, special_pay=1000)
    original = run(payload)['months'][0]
    payload['scenarios'][0]['military_brokerage_pct'] = 10
    row = run(payload)['months'][0]
    assert row['flow']['brokerage_target'] == 1000  # basic pay only
    assert row['flow']['brokerage_contribution'] == 1000
    assert row['flow']['surplus'] == original['flow']['surplus'] - 1000
    assert row['flow']['tax'] == original['flow']['tax']
    assert row['nominal']['net_worth'] == original['nominal']['net_worth']
    assert row['nominal']['liquid'] == original['nominal']['liquid']
    assert row['nominal']['brokerage'] == 1000
    assert row['nominal']['cash'] + row['nominal']['brokerage'] == row['nominal']['liquid']


def test_equal_returns_preserve_wealth_and_higher_returns_change_it(payload):
    payload['assumptions'].update(liquid_return=4, brokerage_return=4)
    original = run(payload)['rows'][-1]['nominal']['net_worth']
    payload['scenarios'][0]['military_brokerage_pct'] = 25
    assert run(payload)['rows'][-1]['nominal']['net_worth'] == original
    payload['assumptions']['brokerage_return'] = 8
    assert run(payload)['rows'][-1]['nominal']['net_worth'] > original


@pytest.mark.parametrize('spending,funded,missed,shortfall', [(9500, 500, 1500, 0), (11000, 0, 2000, 1000)])
def test_brokerage_is_limited_to_surplus_not_existing_assets(payload, spending, funded, missed, shortfall):
    payload['scenarios'][0].update(military_brokerage_pct=20, spending=spending)
    row = run(payload)['months'][0]
    assert row['flow']['brokerage_contribution'] == funded
    assert row['flow']['brokerage_unfunded'] == missed
    assert row['flow']['shortfall'] == shortfall
    payload['baseline']['liquid'] = 50000
    assert run(payload)['months'][0]['flow']['brokerage_contribution'] == funded


def test_brokerage_switches_rates_at_civilian_job_and_stops_with_salary(payload):
    payload['scenarios'][1].update(exit_years=.5, gap_months=2, salary=120000, salary_growth=0,
                                    military_brokerage_pct=10, civilian_brokerage_pct=20, work_end_age=39)
    rows = run(payload, 1)['months']
    assert rows[5]['flow']['brokerage_contribution'] == 1000
    assert rows[6]['flow']['brokerage_target'] == 0
    assert rows[7]['flow']['brokerage_target'] == 0
    assert rows[8]['flow']['brokerage_contribution'] == 2000
    assert rows[12]['flow']['brokerage_target'] == 0


def test_brokerage_uses_own_return_and_is_spent_after_cash(payload):
    payload['baseline'].update(liquid=1200, brokerage=1000)
    payload['assumptions']['brokerage_return'] = 12
    payload['scenarios'][1]['civilian_spending'] = 500
    result = run(payload, 1)
    assert result['rows'][0]['nominal']['liquid'] == 1200
    assert result['rows'][0]['nominal']['cash'] == 200
    first = result['months'][0]
    assert first['flow']['brokerage_withdrawal'] == 300
    assert first['nominal']['cash'] == 0
    assert first['nominal']['brokerage'] == pytest.approx(1000 * 1.12 ** (1 / 12) - 300, abs=.01)
    assert first['flow']['shortfall'] == 0
    assert result['months'][2]['flow']['shortfall'] > 0
    assert result['months'][2]['nominal']['brokerage'] == 0


def test_brokerage_flows_reconcile_annual_and_real(payload):
    payload['scenarios'][0]['military_brokerage_pct'] = 10
    payload['assumptions']['inflation'] = 3
    result = run(payload)
    year = result['rows'][1]
    assert year['flow']['brokerage_contribution'] == 12000
    assert year['flow']['brokerage_target'] == 12000
    assert year['real']['brokerage'] == pytest.approx(year['nominal']['brokerage'] / 1.03, abs=.01)
    assert year['real_flow']['brokerage_contribution'] == pytest.approx(
        sum(row['real_flow']['brokerage_contribution'] for row in result['months'][:12]), abs=.06)


def test_legacy_inputs_keep_combined_assets_and_no_brokerage_transfers(payload):
    payload['baseline'].update(liquid=12345)
    del payload['baseline']['brokerage']
    del payload['assumptions']['brokerage_return']
    for scenario in payload['scenarios']:
        del scenario['military_brokerage_pct']
        del scenario['civilian_brokerage_pct']
    result = run(payload)
    assert result['rows'][0]['nominal']['cash'] == 12345
    assert all(row['nominal']['brokerage'] == 0 for row in result['months'])
    assert all(row['flow']['brokerage_contribution'] == 0 for row in result['months'])


def test_brokerage_validation_and_persistence(client, payload):
    payload['baseline'].update(liquid=10000, brokerage=10001)
    assert client.post('/military-career/calculate', json=payload).status_code == 422
    payload['baseline']['brokerage'] = 6000
    payload['scenarios'][0]['military_brokerage_pct'] = 101
    assert client.post('/military-career/calculate', json=payload).status_code == 422
    payload['scenarios'][0].update(military_brokerage_pct=10, civilian_brokerage_pct=15)
    from app.database import get_db
    db = SimpleNamespace(execute=AsyncMock(), commit=AsyncMock())
    client.app.dependency_overrides[get_db] = lambda: db
    response = client.put('/military-career/saved/00000000-0000-4000-8000-000000000001', json=payload)
    assert response.status_code == 200
    saved = json.loads(db.execute.call_args.args[0].compile().params['value'])
    assert saved['baseline']['brokerage'] == '6000'
    assert saved['scenarios'][0]['military_brokerage_pct'] == '10'
    assert saved['scenarios'][0]['civilian_brokerage_pct'] == '15'


@pytest.mark.asyncio
async def test_linked_brokerage_is_imported_as_subset_of_accessible_total(monkeypatch):
    from app.routers import military_career
    monkeypatch.setattr(military_career.PlanningService, 'get_starting_snapshot', AsyncMock(return_value={
        'cash': Decimal('2000'), 'taxable': Decimal('8000'), 'retirement': Decimal('30000'),
        'real_estate_equity': Decimal('0'), 'liabilities': Decimal('0'),
    }))
    db = SimpleNamespace(execute=AsyncMock(return_value=[]))
    imported = await military_career.starting_balances(db)
    assert imported['values']['liquid'] == 10000
    assert imported['values']['brokerage'] == 8000
    assert defaults(imported['as_of'], imported['values'])['baseline']['brokerage'] == 8000


# ---------------------------------------------------------------- PERF-6: payload size

def test_monthly_rows_are_optional_and_annual_results_identical(payload):
    payload["profile"]["horizon_age"] = 70
    parsed = CareerInputs.model_validate(payload)
    full = compare(parsed)
    annual_only = compare(parsed, include_months=False)
    for with_months, without in zip(full["scenarios"], annual_only["scenarios"]):
        assert "months" in with_months and "months" not in without
        assert without == {k: v for k, v in with_months.items() if k != "months"}


def test_calculate_route_skips_monthly_rows_on_request(client, payload):
    full = client.post("/military-career/calculate", json=payload)
    lean = client.post("/military-career/calculate?monthly=false", json=payload)
    assert full.status_code == lean.status_code == 200
    assert all("months" in s for s in full.json()["scenarios"])  # default unchanged
    assert all("months" not in s for s in lean.json()["scenarios"])
    assert len(lean.content) * 5 < len(full.content)


def test_page_script_requests_monthly_rows_only_for_the_monthly_view():
    script = open("app/static/js/military-career.js").read()
    assert "/calculate?monthly=${wantsMonthly()}" in script
    assert 'return $("frequency").value === "months";' in script
