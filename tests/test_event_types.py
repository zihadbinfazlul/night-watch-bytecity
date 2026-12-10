"""Every event type's required fields, and the boundary values.

Problem Statement 7.3 lists the fields of every event type; 7.4 gives each
field's type; 7.5-7.7 give the nested blocks.  This module walks that table
event by event, so no type can quietly lose a required field or gain a wrong
one.

The negative cases matter as much as the positive ones: a field that is
absent, null, or the wrong type must be refused, and a refused event must
change nothing.
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from audit_helpers import CUSTOMER, envelope, session_start

CUSTOMER_BLOCK = dict(CUSTOMER)


def _customer() -> dict:
    return dict(CUSTOMER_BLOCK)


def _counterparty() -> dict:
    return {
        "account_id": "X-771",
        "bank": "Eastern Bank",
        "name": "Rakib Traders",
        "first_seen": None,
    }


def _merchant() -> dict:
    return {"id": "M-9", "category": "GROCERY", "country": "BD"}


def _beneficiary() -> dict:
    return {"account_id": "X-771", "bank": "Eastern Bank", "name": "Rakib"}


# A complete, valid body for every event type.  Each entry is
# (event type, the fields beyond the envelope).
VALID_EVENTS: dict[str, dict] = {
    "LOGIN": {
        "customer": _customer(),
        "device_id": "D-ff02",
        "geo": "Dhaka",
        "success": False,
    },
    "SIM_SWAP": {"customer": _customer()},
    "DEVICE_CHANGE": {
        "customer": _customer(),
        "old_device_id": "D-old",
        "new_device_id": "D-new",
    },
    "PASSWORD_RESET": {
        "customer": _customer(),
        "device_id": "D-ff02",
        "method": "SMS_OTP",
    },
    "BENEFICIARY_ADD": {"customer": _customer(), "beneficiary": _beneficiary()},
    "TRANSFER": {
        "customer": _customer(),
        "account_id": "A-113",
        "amount": 15000,
        "rail": "NPSB",
        "device_id": "D-ff02",
        "geo": "Dhaka",
        "counterparty": _counterparty(),
    },
    "MFS_CASHOUT": {
        "customer": _customer(),
        "account_id": "A-113",
        "amount": 3000,
        "agent_id": "AG-77",
        "geo": "Dhaka",
    },
    "CARD_TXN": {
        "customer": _customer(),
        "account_id": "A-113",
        "amount": 4500,
        "card_id": "CRD-4417",
        "merchant": _merchant(),
        "entry_mode": "ONLINE",
    },
    "BILL_PAY": {
        "customer": _customer(),
        "account_id": "A-113",
        "amount": 1200,
        "biller_category": "ELECTRICITY",
    },
    "SALARY_CREDIT": {
        "customer": _customer(),
        "account_id": "A-113",
        "amount": 30000,
        "source": "ACME LTD",
    },
    "REMITTANCE_IN": {
        "customer": _customer(),
        "account_id": "A-113",
        "amount": 25000,
        "source_country": "UK",
    },
    "ANALYST_VERDICT": {"ref_seq": 2, "verdict": "FRAUD"},
    "SESSION_END": {},
}


@pytest.fixture()
def night(client: TestClient) -> TestClient:
    """A client with one night already started."""
    response = client.post("/decide", json=session_start())
    assert response.status_code == 200, response.json()
    return client


def _event(etype: str, seq: int = 2, **overrides) -> dict:
    body = dict(VALID_EVENTS[etype])
    body.update(overrides)
    event = envelope(seq, etype, **body)
    return event


@pytest.mark.parametrize("etype", sorted(VALID_EVENTS))
def test_a_complete_event_of_every_type_is_accepted(
    night: TestClient, etype: str
) -> None:
    """Every event type's documented fields are enough to be accepted."""
    response = night.post("/decide", json=_event(etype))
    assert response.status_code == 200, (etype, response.json())
    body = response.json()
    assert body["decision"] in {"APPROVE", "HOLD", "DECLINE", "ACK"}, body


REQUIRED_FIELD_PAIRS: list[tuple[str, str]] = [
    (etype, field)
    for etype, fields in (
        ("ANALYST_VERDICT", ("ref_seq", "verdict")),
        ("BENEFICIARY_ADD", ("customer", "beneficiary")),
        ("BILL_PAY", ("customer", "account_id", "amount", "biller_category")),
        ("CARD_TXN", ("customer", "account_id", "amount", "card_id",
                      "merchant", "entry_mode")),
        ("DEVICE_CHANGE", ("customer", "old_device_id", "new_device_id")),
        ("LOGIN", ("customer", "device_id", "geo", "success")),
        ("MFS_CASHOUT", ("customer", "account_id", "amount", "agent_id", "geo")),
        ("PASSWORD_RESET", ("customer", "device_id", "method")),
        ("REMITTANCE_IN", ("customer", "account_id", "amount", "source_country")),
        ("SALARY_CREDIT", ("customer", "account_id", "amount", "source")),
        ("SIM_SWAP", ("customer",)),
        ("TRANSFER", ("customer", "account_id", "amount", "rail", "device_id",
                      "geo", "counterparty")),
    )
    for field in fields
]


def test_the_required_field_table_is_exactly_the_one_in_section_7_3() -> None:
    """7.3 lists the fields of every type; 7.3 ends "Every listed field is
    required, except memo".  The implementation must match that table
    exactly -- no field added, none dropped."""
    from app.constants import REQUIRED_FIELDS_BY_TYPE
    expected: dict[str, tuple[str, ...]] = {}
    for etype, field in REQUIRED_FIELD_PAIRS:
        expected.setdefault(etype, ())
        expected[etype] = expected[etype] + (field,)
    actual = {
        etype: tuple(fields)
        for etype, fields in REQUIRED_FIELDS_BY_TYPE.items()
        if etype != "SESSION_START" and etype != "RULES_UPDATE"
        and etype != "SESSION_END"
    }
    assert actual == expected


@pytest.mark.parametrize(
    "etype, field", REQUIRED_FIELD_PAIRS,
    ids=[f"{t}-{f}" for t, f in REQUIRED_FIELD_PAIRS],
)
def test_a_missing_required_field_of_every_type_is_refused(
    night: TestClient, etype: str, field: str
) -> None:
    """A field that belongs to this event type must be demanded."""
    event = _event(etype)
    del event[field]
    response = night.post("/decide", json=event)

    assert response.status_code == 400, (etype, field, response.json())
    assert response.json() == {"error": "MISSING_FIELD"}


@pytest.mark.parametrize(
    "etype, field", REQUIRED_FIELD_PAIRS,
    ids=[f"{t}-{f}" for t, f in REQUIRED_FIELD_PAIRS],
)
def test_a_null_required_field_of_every_type_is_refused(
    night: TestClient, etype: str, field: str
) -> None:
    """8.4: MISSING_FIELD covers "absent, or present with the value null"."""
    event = _event(etype)
    event[field] = None
    response = night.post("/decide", json=event)

    assert response.status_code == 400, (etype, field, response.json())
    assert response.json() == {"error": "MISSING_FIELD"}


# ---------------------------------------------------------------------------
# Type-specific checks
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "etype, field, value",
    [
        ("TRANSFER", "rail", "NOT_A_RAIL"),
        ("TRANSFER", "rail", "npsb"),
        ("CARD_TXN", "entry_mode", "SMS"),
        ("CARD_TXN", "entry_mode", "online"),
        ("ANALYST_VERDICT", "verdict", "MAYBE"),
        ("ANALYST_VERDICT", "verdict", "fraud"),
    ],
)
def test_an_enum_value_that_is_not_documented_is_refused(
    night: TestClient, etype: str, field: str, value: str
) -> None:
    """8.2: "Enum values must match exactly (upper case, underscores)." """
    event = _event(etype)
    event[field] = value
    response = night.post("/decide", json=event)

    assert response.status_code == 400, (etype, field, value, response.json())
    assert response.json() == {"error": "INVALID_FIELD"}


@pytest.mark.parametrize(
    "etype, field, value",
    [
        ("TRANSFER", "amount", 0),
        ("TRANSFER", "amount", -1),
        ("MFS_CASHOUT", "amount", 0),
        ("CARD_TXN", "amount", 0),
        ("BILL_PAY", "amount", -100),
        ("SALARY_CREDIT", "amount", 0),
        ("REMITTANCE_IN", "amount", -5),
        ("TRANSFER", "amount", 1500.5),
        ("TRANSFER", "amount", "15000"),
        ("TRANSFER", "amount", True),
    ],
)
def test_a_money_amount_must_be_a_positive_whole_number(
    night: TestClient, etype: str, field: str, value: object
) -> None:
    """7.4: "amount integer -- Positive whole Taka." """
    event = _event(etype)
    event[field] = value
    response = night.post("/decide", json=event)

    assert response.status_code == 400, (etype, value, response.json())
    assert response.json() == {"error": "INVALID_FIELD"}


@pytest.mark.parametrize(
    "etype, field, value",
    [
        ("TRANSFER", "account_id", 113),
        ("TRANSFER", "device_id", 42),
        ("MFS_CASHOUT", "agent_id", 77),
        ("CARD_TXN", "card_id", 4417),
        ("BILL_PAY", "biller_category", 3),
        ("SALARY_CREDIT", "source", 5),
        ("REMITTANCE_IN", "source_country", 5),
        ("DEVICE_CHANGE", "old_device_id", 1),
        ("DEVICE_CHANGE", "new_device_id", 1),
        ("PASSWORD_RESET", "method", 1),
        ("PASSWORD_RESET", "device_id", 7),
        ("LOGIN", "geo", 12),
        ("LOGIN", "success", "true"),
        ("LOGIN", "success", 1),
    ],
)
def test_a_string_field_must_carry_a_string(
    night: TestClient, etype: str, field: str, value: object
) -> None:
    """7.4 gives every one of these fields the type `string`."""
    event = _event(etype)
    event[field] = value
    response = night.post("/decide", json=event)

    assert response.status_code == 400, (etype, field, value, response.json())
    assert response.json() == {"error": "INVALID_FIELD"}


@pytest.mark.parametrize(
    "etype, field",
    [
        ("TRANSFER", "device_id"),
        ("TRANSFER", "geo"),
        ("MFS_CASHOUT", "agent_id"),
        ("MFS_CASHOUT", "geo"),
        ("CARD_TXN", "card_id"),
        ("BILL_PAY", "biller_category"),
        ("SALARY_CREDIT", "source"),
        ("REMITTANCE_IN", "source_country"),
        ("DEVICE_CHANGE", "old_device_id"),
        ("DEVICE_CHANGE", "new_device_id"),
        ("PASSWORD_RESET", "method"),
        ("PASSWORD_RESET", "device_id"),
        ("LOGIN", "device_id"),
        ("LOGIN", "geo"),
    ],
)
def test_an_empty_string_is_a_legal_string_value(
    night: TestClient, etype: str, field: str
) -> None:
    """7.4 types these fields `string` and says nothing about emptiness.

    The statement only rejects "the wrong type or an impossible value", and
    an empty string is a string, so it must be accepted rather than refused.
    """
    event = _event(etype)
    event[field] = ""
    response = night.post("/decide", json=event)

    assert response.status_code == 200, (etype, field, response.json())


@pytest.mark.parametrize(
    "etype, field, value",
    [
        ("LOGIN", "success", "false"),
        ("LOGIN", "success", 1),
        ("LOGIN", "success", 0),
    ],
)
def test_the_login_success_flag_must_be_a_real_boolean(
    night: TestClient, etype: str, field: str, value: object
) -> None:
    """7.4: "success boolean -- Whether the login succeeded." """
    event = _event(etype)
    event[field] = value
    response = night.post("/decide", json=event)

    assert response.status_code == 400, (etype, value, response.json())
    assert response.json() == {"error": "INVALID_FIELD"}


def test_a_null_login_success_flag_is_a_missing_field(
    night: TestClient,
) -> None:
    """8.4: MISSING_FIELD covers "absent, or present with the value null"."""
    event = _event("LOGIN")
    event["success"] = None
    response = night.post("/decide", json=event)

    assert response.status_code == 400, response.json()
    assert response.json() == {"error": "MISSING_FIELD"}


@pytest.mark.parametrize(
    "etype",
    ["LOGIN", "SIM_SWAP", "DEVICE_CHANGE", "PASSWORD_RESET", "BENEFICIARY_ADD",
     "TRANSFER", "MFS_CASHOUT", "CARD_TXN", "BILL_PAY", "SALARY_CREDIT",
     "REMITTANCE_IN"],
)
def test_a_customer_block_must_be_a_complete_object(
    night: TestClient, etype: str
) -> None:
    """7.5: the customer block has seven required fields."""
    event = _event(etype)
    event["customer"] = {"id": "C-113"}
    response = night.post("/decide", json=event)

    assert response.status_code == 400, (etype, response.json())
    assert response.json() == {"error": "MISSING_FIELD"}


@pytest.mark.parametrize(
    "etype, field",
    [
        ("TRANSFER", "counterparty"),
        ("CARD_TXN", "merchant"),
        ("BENEFICIARY_ADD", "beneficiary"),
    ],
)
def test_a_nested_block_must_be_an_object(
    night: TestClient, etype: str, field: str
) -> None:
    event = _event(etype)
    event[field] = "not-an-object"
    response = night.post("/decide", json=event)

    assert response.status_code == 400, (etype, field, response.json())
    assert response.json() == {"error": "INVALID_FIELD"}


@pytest.mark.parametrize(
    "etype, field",
    [
        ("TRANSFER", "counterparty"),
        ("CARD_TXN", "merchant"),
        ("BENEFICIARY_ADD", "beneficiary"),
    ],
)
def test_a_nested_block_with_a_missing_sub_field_is_refused(
    night: TestClient, etype: str, field: str
) -> None:
    event = _event(etype)
    block = dict(event[field])
    first = sorted(block)[0]
    del block[first]
    event[field] = block
    response = night.post("/decide", json=event)

    assert response.status_code == 400, (etype, field, response.json())
    assert response.json() == {"error": "MISSING_FIELD"}


def test_a_transfer_may_carry_a_memo_or_may_not(client: TestClient) -> None:
    """7.3: "memo (optional)" -- absent or null are both fine."""
    client.post("/decide", json=session_start())

    with_memo = _event("TRANSFER", seq=2, memo="invest bonus")
    assert client.post("/decide", json=with_memo).status_code == 200

    without = _event(
        "TRANSFER",
        seq=3,
        ts="2026-12-10T23:30:00+06:00",
        received_at="2026-12-10T23:30:02+06:00",
    )
    assert "memo" not in without
    assert client.post("/decide", json=without).status_code == 200

    null_memo = _event(
        "TRANSFER",
        seq=4,
        ts="2026-12-10T23:40:00+06:00",
        received_at="2026-12-10T23:40:02+06:00",
        memo=None,
    )
    assert client.post("/decide", json=null_memo).status_code == 200


def test_an_extra_unknown_field_is_ignored(client: TestClient) -> None:
    """7.4: "Fields that are not listed in this document may appear on any
    event.  Ignore them." """
    client.post("/decide", json=session_start())

    event = _event("LOGIN", seq=2, something_new="whatever")
    response = client.post("/decide", json=event)
    assert response.status_code == 200, response.json()
