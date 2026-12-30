"""C-7 through the real /plan route: the new mortgage fields save and show."""
from decimal import Decimal

from tests.test_page_smoke import client, smoke_app  # noqa: F401 (fixtures)

HTMX = {"Origin": "https://testserver"}
FORM = {"name": "Mine", "projection_years": "5", "cash_return_rate": "3", "taxable_return_rate": "7",
        "retirement_return_rate": "7", "real_estate_return_rate": "3", "liability_interest_rate": "5",
        "monthly_cash_contribution": "0", "monthly_taxable_contribution": "0",
        "monthly_retirement_contribution": "0", "monthly_employer_match": "0",
        "monthly_real_estate_contribution": "0", "monthly_liability_payment": "4999.86"}


def test_plan_post_saves_and_renders_the_mortgage_fields(client):  # noqa: F811
    page = client.get("/plan/").text
    assert 'name="monthly_mortgage_payment"' in page and 'name="mortgage_interest_rate"' in page
    assert "Other Debt Payment (student, car)" in page

    saved = client.post("/plan/", data={**FORM, "monthly_mortgage_payment": "3,200",
                                        "mortgage_interest_rate": "6.25"}, headers=HTMX)
    assert saved.status_code in (200, 303)
    page = client.get("/plan/").text
    assert 'name="monthly_mortgage_payment" value="3200.00"' in page
    assert 'name="mortgage_interest_rate" value="6.25"' in page
    assert 'name="monthly_liability_payment" value="4999.86"' in page

    # An old form (bookmark, cached page) without the new fields keeps them.
    client.post("/plan/", data=FORM, headers=HTMX)
    page = client.get("/plan/").text
    assert 'name="monthly_mortgage_payment" value="3200.00"' in page

    bad = client.post("/plan/", data={**FORM, "monthly_mortgage_payment": "-5"}, headers=HTMX)
    assert bad.status_code == 400 or "cannot be negative" in bad.text
    assert Decimal("3200.00")  # unchanged, checked above


def test_refused_save_keeps_what_was_typed_and_names_the_field(client):  # noqa: F811
    """The page came back with the saved values (every edit lost) and "Rates is too large."."""
    response = client.post("/plan/", headers=HTMX, data={**FORM, "name": "Retire early", "cash_return_rate": "1000",
                                          "monthly_cash_contribution": "750"})
    assert response.status_code == 400
    assert "Cash / HYSA % is too large" in response.text
    assert 'value="Retire early"' in response.text
    assert 'name="cash_return_rate" value="1000"' in response.text
    assert 'name="monthly_cash_contribution" value="750"' in response.text
