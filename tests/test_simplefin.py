import pytest
from decimal import Decimal
from datetime import datetime
from app.services.simplefin import SimpleFINClient, SimpleFINAccount, SimpleFINTransaction


def test_infer_account_type_checking():
    account = SimpleFINAccount(
        id="1",
        name="Chase Checking",
        org_name="Chase Bank",
        balance=Decimal("1000"),
        available_balance=Decimal("1000"),
        balance_date=datetime.now(),
        currency="USD",
        transactions=[],
    )
    assert SimpleFINClient.infer_account_type(account) == "checking"


def test_infer_account_type_savings():
    account = SimpleFINAccount(
        id="2",
        name="High Yield Savings",
        org_name="Ally Bank",
        balance=Decimal("5000"),
        available_balance=Decimal("5000"),
        balance_date=datetime.now(),
        currency="USD",
        transactions=[],
    )
    assert SimpleFINClient.infer_account_type(account) == "savings"


def test_infer_account_type_credit_card():
    account = SimpleFINAccount(
        id="3",
        name="Visa Signature",
        org_name="Chase",
        balance=Decimal("-500"),
        available_balance=None,
        balance_date=datetime.now(),
        currency="USD",
        transactions=[],
    )
    assert SimpleFINClient.infer_account_type(account) == "credit_card"


def test_infer_account_type_investment():
    account = SimpleFINAccount(
        id="4",
        name="Individual Brokerage",
        org_name="Fidelity",
        balance=Decimal("50000"),
        available_balance=None,
        balance_date=datetime.now(),
        currency="USD",
        transactions=[],
    )
    assert SimpleFINClient.infer_account_type(account) == "investment"


def test_is_liability():
    assert SimpleFINClient.is_liability("credit_card") is True
    assert SimpleFINClient.is_liability("loan") is True
    assert SimpleFINClient.is_liability("checking") is False
    assert SimpleFINClient.is_liability("savings") is False
    assert SimpleFINClient.is_liability("investment") is False


def test_encrypt_decrypt_credentials():
    original = "https://bridge.simplefin.org/simplefin/access/abc123"
    encrypted = SimpleFINClient.encrypt_credentials(original)
    decrypted = SimpleFINClient.decrypt_credentials(encrypted)
    assert decrypted == original
    assert encrypted != original


# ROADMAP B-20: keywords matched as substrings, so "SavorOne Card" read as
# savings ("sav"), "Tiara Checking" as investment ("ira") and any credit union
# account as a credit card ("credit").
def _account(name, org_name="Some Bank"):
    return SimpleFINAccount(
        id="x", name=name, org_name=org_name, balance=Decimal("0"), available_balance=None,
        balance_date=datetime.now(), currency="USD", transactions=[],
    )


@pytest.mark.parametrize("name, org_name, expected", [
    ("SavorOne Card", "Capital One", "credit_card"),
    ("Savor Rewards Credit Card", "Capital One", "credit_card"),
    ("Tiara Checking", "Some Bank", "checking"),
    ("Mirage Savings", "Some Bank", "savings"),
    ("Credit Union Savings", "Navy Federal Credit Union", "savings"),
    ("Share Checking", "Navy Federal Credit Union", "checking"),
    ("Everyday Account", "Navy Federal Credit Union", "other"),
    ("Platinum Card", "American Express", "credit_card"),
    ("Amex Gold", "American Express", "credit_card"),
    ("Saving Account", "Some Bank", "savings"),
    ("Money Market", "Some Bank", "savings"),
    ("Roth IRA", "Fidelity", "investment"),
    ("401(k)", "Employer Plan", "investment"),
    ("Traditional 401k", "Employer Plan", "investment"),
    ("Joint Account", "Vanguard", "investment"),
    ("Auto Loan", "Some Bank", "loan"),
    ("Home Mortgage", "Some Bank", "loan"),
    ("Accountant Fees", "Some Bank", "other"),
    ("Visa Signature", "Chase", "credit_card"),
    ("Chase Checking", "Chase Bank", "checking"),
])
def test_infer_account_type_uses_whole_words(name, org_name, expected):
    assert SimpleFINClient.infer_account_type(_account(name, org_name)) == expected
