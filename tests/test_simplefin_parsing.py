"""SimpleFIN responses are untrusted: odd values must not poison the database
or fail the whole sync (security review, 12-31)."""
import json
from decimal import Decimal

import httpx
import pytest

from app.services.simplefin import MAX_DESCRIPTION_LENGTH, MAX_NAME_LENGTH, SimpleFINClient

URL = "https://user:pass@bridge.simplefin.org/simplefin"


@pytest.fixture
def respond(monkeypatch):
    """Serve the given raw JSON text (so NaN/Infinity literals can be sent)."""
    holder = {}
    real_init = httpx.AsyncClient.__init__

    def init(self, *args, **kwargs):
        kwargs["transport"] = httpx.MockTransport(lambda request: httpx.Response(200, text=holder["text"]))
        real_init(self, *args, **kwargs)

    monkeypatch.setattr(httpx.AsyncClient, "__init__", init)

    async def fetch(payload):
        holder["text"] = payload if isinstance(payload, str) else json.dumps(payload)
        client = SimpleFINClient(URL)
        return await client.fetch_accounts(), client

    return fetch


def account(account_id="a1", transactions=(), **extra):
    data = {"id": account_id, "name": "Checking", "org": {"name": "Bank"}, "balance": "10.00",
            "balance-date": 1767000000, "transactions": list(transactions)}
    data.update(extra)
    return data


def txn(txn_id="t1", **extra):
    data = {"id": txn_id, "posted": 1767000000, "amount": "-4.20", "description": "Coffee"}
    data.update(extra)
    return data


@pytest.mark.parametrize("bad_amount", ["NaN", "Infinity", "-Infinity", "1e20", "abc", None, True])
async def test_bad_amounts_are_skipped_not_stored(respond, bad_amount):
    accounts, client = await respond({"accounts": [account(transactions=[txn("bad", amount=bad_amount), txn("ok")])]})
    assert [t.id for t in accounts[0].transactions] == ["ok"]
    assert all(t.amount.is_finite() for t in accounts[0].transactions)
    assert any("Skipped transaction bad in Checking" in e for e in client.last_errors)


async def test_json_nan_literal_balance_skips_only_that_account(respond):
    text = '{"accounts":[%s,{"id":"bad","name":"X","org":{"name":"B"},"balance":NaN,"transactions":[]}]}' % (
        json.dumps(account("good")),)
    accounts, client = await respond(text)
    assert [a.id for a in accounts] == ["good"]
    assert any("Skipped account #2" in e and "balance" in e for e in client.last_errors)


@pytest.mark.parametrize("bad", [{"posted": None}, {"posted": 0}, {"posted": -5}, {"posted": 99999999999999},
                                 {"posted": "soon"}, {"id": None}, {"id": "x" * 300}])
async def test_one_bad_transaction_doesnt_fail_other_accounts(respond, bad):
    payload = {"accounts": [account("good", [txn("g1")]), account("other", [txn("b1", **bad), txn("b2")])]}
    accounts, client = await respond(payload)
    assert [a.id for a in accounts] == ["good", "other"]
    assert [t.id for t in accounts[1].transactions] == ["b2"]
    assert client.last_errors


async def test_nulls_and_overlong_text_are_tolerated(respond):
    payload = {"accounts": [account(name="N" * 400, org=None, transactions=[
        txn(description=None), txn("t2", description="D" * 900)])]}
    accounts, _ = await respond(payload)
    acc = accounts[0]
    assert len(acc.name) == MAX_NAME_LENGTH and acc.org_name == "Unknown"
    assert acc.transactions[0].description == ""
    assert len(acc.transactions[1].description) == MAX_DESCRIPTION_LENGTH


async def test_duplicate_transaction_ids_in_one_response_keep_the_first(respond):
    accounts, _ = await respond({"accounts": [account(transactions=[txn("t1", amount="1"), txn("t1", amount="2")])]})
    assert [(t.id, t.amount) for t in accounts[0].transactions] == [("t1", Decimal("1.00"))]


async def test_amounts_are_rounded_to_cents_and_good_data_unchanged(respond):
    accounts, client = await respond({"accounts": [account(transactions=[txn(amount=-4.2), txn("t2", amount="12.345")])]})
    assert [t.amount for t in accounts[0].transactions] == [Decimal("-4.20"), Decimal("12.35")]
    assert accounts[0].balance == Decimal("10.00")
    assert client.last_errors == []


async def test_skip_messages_are_capped(respond):
    bad = [txn(f"t{i}", amount="NaN") for i in range(25)]
    _, client = await respond({"accounts": [account(transactions=bad)]})
    assert len(client.last_errors) == 11 and "15 more" in client.last_errors[-1]


async def test_descriptions_keep_their_inner_spacing(respond):
    """Rules, search and years of stored rows use the raw text: only the ends
    are trimmed (and NUL, which Postgres refuses, removed)."""
    payload = {"accounts": [account(transactions=[txn(description="  POS PURCHASE    STORE\t12\x00 ")])]}
    accounts, _ = await respond(payload)
    assert accounts[0].transactions[0].description == "POS PURCHASE    STORE\t12"


@pytest.mark.parametrize("extra", [{"available-balance": "NaN"}, {"available-balance": "lots"},
                                   {"balance-date": "yesterday"}, {"balance-date": 99999999999999},
                                   {"balance-date": 0}])
async def test_bad_optional_account_values_keep_the_account(respond, extra):
    accounts, _ = await respond({"accounts": [account(transactions=[txn()], **extra)]})
    assert [t.id for t in accounts[0].transactions] == ["t1"]
    assert accounts[0].available_balance is None or "available-balance" not in extra


async def test_pending_rows_without_a_posted_date_are_left_silently(respond):
    payload = {"accounts": [account(transactions=[txn("p1", posted=0, pending=True), txn("t2")])]}
    accounts, client = await respond(payload)
    assert [t.id for t in accounts[0].transactions] == ["t2"]
    assert not client.last_errors
