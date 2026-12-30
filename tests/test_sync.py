import pytest
from app.services.sync import SyncService


def test_clean_description():
    test_cases = [
        ("AMAZON.COM*AB1CD2EF3", "Amazon.Com"),
        ("PURCHASE AUTHORIZED ON 01/15 STARBUCKS", "Starbucks"),
        ("CHECKCARD 0115 WALMART SUPERCENTER", "Walmart Supercenter"),
        ("SQ *COFFEE SHOP 12345678", "Coffee Shop"),
        ("ACH PAYMENT NETFLIX.COM", "Netflix.Com"),
    ]

    for original, expected in test_cases:
        result = SyncService._clean_description(original)
        assert expected.lower() in result.lower(), f"Expected '{expected}' in '{result}' for input '{original}'"


def test_is_transfer():
    # C-12: payment apps are real spending/income, no longer auto-flagged.
    assert SyncService._is_transfer("ZELLE TO JOHN DOE") is False
    assert SyncService._is_transfer("VENMO PAYMENT") is False
    assert SyncService._is_transfer("PAYPAL *SPOTIFY") is False
    assert SyncService._is_transfer("Wire Transfer") is True
    assert SyncService._is_transfer("AMAZON PURCHASE") is False
    assert SyncService._is_transfer("STARBUCKS COFFEE") is False


def test_is_transfer_matches_whole_words_only():
    assert SyncService._is_transfer("VERIZON WIRELESS PAYMENT") is False
    assert SyncService._is_transfer("TRANSFERWISE FEE") is False
    assert SyncService._is_transfer("ONLINE XFER TO SAVINGS") is True
    assert SyncService._is_transfer("CASH APP*JANE") is False


def test_clean_description_keeps_long_words_and_numbered_merchants():
    assert SyncService._clean_description("CHECKCARD 0115 WALMART SUPERCENTER") == "Walmart Supercenter"
    assert SyncService._clean_description("1800 FLOWERS") == "1800 Flowers"
    assert SyncService._clean_description("AMAZON MKTPLACE AB12CD34EF") == "Amazon Mktplace"


# C-12: credit card payments. The checking side used to count as Uncategorized
# spending on top of the purchases it pays for.
@pytest.mark.parametrize("description, amount, account_type, expected", [
    # the card side: money in, described as a payment
    ("PAYMENT THANK YOU", "640.00", "credit_card", True),
    ("AUTOPAY PAYMENT - THANK YOU", "640.00", "credit_card", True),
    ("MOBILE PYMT", "100.00", "credit_card", True),
    ("AMAZON.COM REFUND", "20.00", "credit_card", False),
    ("PAYMENT THANK YOU", "-5.00", "credit_card", False),
    # refunds and reversals on the card are not payments
    ("AMAZON MKTPLACE PMTS REFUND", "20.00", "credit_card", False),
    ("PAYPAL PAYMENT REVERSAL", "20.00", "credit_card", False),
    ("PAYMENT RETURNED", "20.00", "credit_card", False),
    # the paying side: money out, to a card
    ("CHASE CREDIT CRD AUTOPAY", "-640.00", "checking", True),
    ("AMEX EPAYMENT ACH PMT", "-300.00", "checking", True),
    ("DISCOVER E-PAYMENT", "-50.00", "checking", True),
    ("CAPITAL ONE CRCARDPMT", "-75.00", "savings", True),
    ("APPLECARD GSBANK PAYMENT", "-75.00", "checking", True),
    ("WF CREDIT CARD AUTO PAY", "-75.00", "checking", True),
    ("BK OF AMER VISA ONLINE PMT", "-75.00", "checking", True),
    ("CARDMEMBER SERV WEB PYMT", "-90.00", "checking", True),
    # bills paid by autopay are real spending
    ("GEICO AUTOPAY", "-120.00", "checking", False),
    ("VERIZON WIRELESS PAYMENT", "-80.00", "checking", False),
    ("COMCAST ONLINE PAYMENT", "-99.00", "checking", False),
    # debit-card purchases and money in are not card payments
    ("DEBIT CARD PURCHASE WALMART PAYMENT", "-40.00", "checking", False),
    ("POS VISA PAYMENT STARBUCKS", "-6.00", "checking", False),
    ("CHASE CREDIT CRD AUTOPAY", "640.00", "checking", False),
    # loan payments, and debit-card purchases and bills that say "card"
    ("DISCOVER STUDENT LOAN PAYMENT", "-50.00", "checking", False),
    ("DISCOVER PERSONAL LOAN PMT", "-50.00", "checking", False),
    ("AMEX PERSONAL LOAN PAYMENT", "-50.00", "checking", False),
    ("CARD 1234 NETFLIX AUTOPAY", "-50.00", "checking", False),
    ("RECURRING CARD PMT NETFLIX", "-50.00", "checking", False),
    ("CARD PMT VERIZON", "-50.00", "checking", False),
    ("EZPASS CARD REPLENISH AUTOPAY", "-50.00", "checking", False),
    ("PAYMENT VIA CARD ON FILE STATE FARM", "-50.00", "checking", False),
    ("SQ *CARD PAYMENT JOES", "-50.00", "checking", False),
    ("GREEN DOT CARD PAYMENT", "-50.00", "checking", False),
    ("STARBUCKS", "-6.00", "checking", False),
])
def test_is_card_payment(description, amount, account_type, expected):
    from decimal import Decimal

    from app.models import AccountType

    assert SyncService._is_card_payment(description, Decimal(amount), AccountType(account_type)) is expected


@pytest.mark.parametrize("description, amount, account_type, flow, card_synced, expected", [
    # a rule into a flow category counts the savings/investment side only, so
    # one rule matching both sides of a move doesn't count it twice
    ("ONLINE TRANSFER FROM CHK", "500", "savings", True, True, False),
    ("ONLINE TRANSFER TO CHK", "-200", "investment", True, True, False),
    ("ONLINE TRANSFER TO SAV", "-500", "checking", True, True, True),
    ("ONLINE TRANSFER", "-500", "credit_card", True, True, True),
    ("ONLINE TRANSFER FROM CHK", "500", "savings", False, True, True),
    # card payments: the paying side only when a card account is synced
    ("CHASE CREDIT CRD AUTOPAY", "-640", "checking", False, True, True),
    ("CHASE CREDIT CRD AUTOPAY", "-640", "checking", False, False, False),
    ("PAYMENT THANK YOU", "640", "credit_card", False, False, True),
    # payment apps and ordinary spending
    ("VENMO *DINNER", "-60", "checking", False, True, False),
    ("PAYPAL INST XFER SPOTIFY", "-11.99", "checking", False, True, True),  # says "xfer"
    ("STARBUCKS", "-6", "checking", True, True, False),
    # a fee is a real charge, never a transfer
    ("WIRE TRANSFER FEE", "-15", "checking", False, True, False),
    ("INTL WIRE TRANSFER FEES", "-45", "checking", False, True, False),
    ("ONLINE XFER FEE", "-3", "savings", True, True, False),
    ("OVERDRAFT TRANSFER SERVICE CHARGE", "-10", "checking", False, True, False),
    ("WIRE TRANSFER FEE REVERSAL", "15", "checking", False, True, False),
    # banks' abbreviations for a fee
    ("WIRE TRANS SVC CHARGE - SEQUENCE: 123 SRF# 456", "-30", "checking", False, True, False),
    ("SERVICE CHG WIRE OUT", "-30", "checking", False, True, False),
    ("OUTGOING WIRE CHARGE", "-30", "checking", False, True, False),
    ("WIRE TRANSFER CHG", "-30", "checking", False, True, False),
    ("XFER OUT CHG", "-3", "checking", False, True, False),
    # "fee" must be a whole word
    ("ONLINE TRANSFER TO COFFEE FUND SAV", "-20", "checking", False, True, True),
    # a transfer that says it had no fee is still a transfer
    ("ONLINE TRANSFER TO SAV 1234 NO FEE", "-500", "checking", False, True, True),
    ("FEE-FREE ONLINE TRANSFER TO SAVINGS", "-500", "checking", False, True, True),
    ("ONLINE TRANSFER FROM CHK 1234 FEE WAIVED", "500", "savings", False, True, True),
    ("WIRE TRANSFER - FEES WAIVED", "-900", "checking", False, True, True),
    # ...but one waived and one charged is still a fee
    ("WIRE TRANSFER FEE - INTL FEE WAIVED", "-15", "checking", False, True, False),
    # card payments skip the fee check: these are payments
    ("CHASE CREDIT CRD AUTOPAY NO FEE", "-640", "checking", False, True, True),
    ("CREDIT CARD AUTOPAY FEE", "-5", "checking", False, True, True),
    # a known miss: a fee word naming the destination. Counted as spending
    # (visible), not hidden; untick it if needed.
    ("TRANSFER TO TUITION FEES SAVINGS", "-300", "checking", False, True, False),
])
def test_decide_is_transfer(description, amount, account_type, flow, card_synced, expected):
    from decimal import Decimal

    from app.models import AccountType

    for kind in (AccountType(account_type), account_type):  # enum or its stored string
        assert SyncService.decide_is_transfer(
            description, Decimal(amount), kind,
            category_has_investment_flow=flow, card_account_synced=card_synced,
        ) is expected
