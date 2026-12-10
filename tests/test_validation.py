"""TASK 2 -- validation testing.

Every scenario here sends a deliberately broken event and checks the
documented answer from Problem Statement 8.4:

    400 MALFORMED_JSON     the body is not valid JSON, or not a JSON object
    400 MISSING_FIELD      a required field is absent, or present with null
    400 INVALID_FIELD      a field has the wrong type or an impossible value
    400 UNKNOWN_TYPE       type is not one of the event types
    400 UNKNOWN_SESSION    the session_id has had no SESSION_START
    400 UNKNOWN_ACCOUNT    an account_id is not in config.accounts

The statement also says: "An invalid event (400) changes no state, is not
stored, and does not take its seq's turn."  That is checked too.
"""

from __future__ import annotations

import copy

import pytest
from fastapi.testclient import TestClient

from audit_helpers import (
    BENEFICIARY,
    COUNTERPARTY,
    CUSTOMER,
    MERCHANT,
    envelope,
    login_event,
    session_start,
    start_night,
    transfer_event,
)


def assert_error(response, status: int, code: str) -> None:
    """The error body is exactly {"error": code}."""
    assert response.status_code == status, response.text
    assert response.json() == {"error": code}


# ---------------------------------------------------------------------------
# MALFORMED_JSON
# ---------------------------------------------------------------------------


def test_malformed_json_body(client: TestClient) -> None:
    """A body that is not JSON at all is MALFORMED_JSON."""
    response = client.post(
        "/decide", content=b"{not json", headers={"Content-Type": "application/json"}
    )

    assert_error(response, 400, "MALFORMED_JSON")


def test_json_that_is_not_an_object(client: TestClient) -> None:
    """Valid JSON that is not an object is MALFORMED_JSON."""
    response = client.post(
        "/decide", content=b"[1, 2, 3]", headers={"Content-Type": "application/json"}
    )

    assert_error(response, 400, "MALFORMED_JSON")


def test_json_scalar_body(client: TestClient) -> None:
    """A bare JSON string is not an event object."""
    response = client.post(
        "/decide", content=b'"hello"', headers={"Content-Type": "application/json"}
    )

    assert_error(response, 400, "MALFORMED_JSON")


def test_empty_body(client: TestClient) -> None:
    """An empty body is not a JSON object."""
    response = client.post(
        "/decide", content=b"", headers={"Content-Type": "application/json"}
    )

    assert_error(response, 400, "MALFORMED_JSON")


# ---------------------------------------------------------------------------
# MISSING_FIELD -- the envelope
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "field",
    ["session_id", "seq", "type", "ts", "received_at"],
)
def test_missing_envelope_field(client: TestClient, field: str) -> None:
    """Problem Statement 7.2: every envelope field is required."""
    start_night(client)
    event = login_event()
    del event[field]

    assert_error(client.post("/decide", json=event), 400, "MISSING_FIELD")


@pytest.mark.parametrize(
    "field",
    ["session_id", "seq", "type", "ts", "received_at"],
)
def test_null_envelope_field(client: TestClient, field: str) -> None:
    """A required field present with the value null is also MISSING_FIELD."""
    start_night(client)
    event = login_event()
    event[field] = None

    assert_error(client.post("/decide", json=event), 400, "MISSING_FIELD")


# ---------------------------------------------------------------------------
# MISSING_FIELD -- per-type fields
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "field",
    ["customer", "device_id", "geo", "success"],
)
def test_missing_login_field(client: TestClient, field: str) -> None:
    """Problem Statement 7.3: LOGIN needs customer, device_id, geo, success."""
    start_night(client)
    event = login_event()
    del event[field]

    assert_error(client.post("/decide", json=event), 400, "MISSING_FIELD")


@pytest.mark.parametrize(
    "field",
    ["customer", "account_id", "amount", "rail", "device_id", "geo", "counterparty"],
)
def test_missing_transfer_field(client: TestClient, field: str) -> None:
    """Problem Statement 7.3: TRANSFER needs seven fields besides the envelope."""
    start_night(client)
    event = transfer_event()
    del event[field]

    assert_error(client.post("/decide", json=event), 400, "MISSING_FIELD")


def test_missing_customer_subfield(client: TestClient) -> None:
    """Problem Statement 7.5: the customer block has seven required fields."""
    start_night(client)
    event = login_event()
    del event["customer"]["home_geo"]

    assert_error(client.post("/decide", json=event), 400, "MISSING_FIELD")


def test_null_customer_subfield(client: TestClient) -> None:
    """A null customer sub-field is MISSING_FIELD too."""
    start_night(client)
    event = login_event()
    event["customer"]["home_geo"] = None

    assert_error(client.post("/decide", json=event), 400, "MISSING_FIELD")


def test_missing_counterparty_subfield(client: TestClient) -> None:
    """The counterparty block needs account_id, bank, name and first_seen."""
    start_night(client)
    event = transfer_event()
    del event["counterparty"]["bank"]

    assert_error(client.post("/decide", json=event), 400, "MISSING_FIELD")


def test_counterparty_first_seen_key_must_be_present(client: TestClient) -> None:
    """first_seen may be null, but the key itself is required."""
    start_night(client)
    event = transfer_event()
    del event["counterparty"]["first_seen"]

    assert_error(client.post("/decide", json=event), 400, "MISSING_FIELD")


def test_counterparty_first_seen_may_be_null(client: TestClient) -> None:
    """A null first_seen is legal: it means a payee never paid before."""
    start_night(client)
    event = transfer_event()
    event["counterparty"]["first_seen"] = None

    response = client.post("/decide", json=event)

    assert response.status_code == 200


def test_missing_merchant_subfield(client: TestClient) -> None:
    """The merchant block needs id, category and country."""
    start_night(client)
    event = envelope(
        2,
        "CARD_TXN",
        customer=dict(CUSTOMER),
        account_id="A-113",
        amount=500,
        card_id="CARD-1",
        merchant=dict(MERCHANT),
        entry_mode="POS",
    )
    del event["merchant"]["category"]

    assert_error(client.post("/decide", json=event), 400, "MISSING_FIELD")


def test_missing_beneficiary_subfield(client: TestClient) -> None:
    """The beneficiary block needs account_id, bank and name."""
    start_night(client)
    event = envelope(
        2,
        "BENEFICIARY_ADD",
        customer=dict(CUSTOMER),
        beneficiary=dict(BENEFICIARY),
    )
    del event["beneficiary"]["name"]

    assert_error(client.post("/decide", json=event), 400, "MISSING_FIELD")


def test_missing_analyst_verdict_fields(client: TestClient) -> None:
    """ANALYST_VERDICT needs ref_seq and verdict."""
    start_night(client)
    event = envelope(2, "ANALYST_VERDICT", ref_seq=1, verdict="FRAUD")
    del event["verdict"]

    assert_error(client.post("/decide", json=event), 400, "MISSING_FIELD")


def test_missing_rules_update_rules(client: TestClient) -> None:
    """RULES_UPDATE needs the rules field."""
    start_night(client)
    event = envelope(2, "RULES_UPDATE")

    assert_error(client.post("/decide", json=event), 400, "MISSING_FIELD")


# ---------------------------------------------------------------------------
# UNKNOWN_TYPE
# ---------------------------------------------------------------------------


def test_unknown_event_type(client: TestClient) -> None:
    """A type that is not in the list is UNKNOWN_TYPE."""
    start_night(client)
    event = login_event(type="TELEPORT")

    assert_error(client.post("/decide", json=event), 400, "UNKNOWN_TYPE")


def test_unknown_event_type_in_session_start(client: TestClient) -> None:
    """SESSION_START is validated the same way."""
    event = session_start()
    event["type"] = "NOT_A_TYPE"

    assert_error(client.post("/decide", json=event), 400, "UNKNOWN_TYPE")


def test_event_type_wrong_case_is_unknown(client: TestClient) -> None:
    """The type list is exact."""
    start_night(client)
    event = login_event(type="login")

    assert_error(client.post("/decide", json=event), 400, "UNKNOWN_TYPE")


# ---------------------------------------------------------------------------
# UNKNOWN_SESSION
# ---------------------------------------------------------------------------


def test_event_for_a_session_that_never_started(client: TestClient) -> None:
    """Problem Statement 8.4: UNKNOWN_SESSION."""
    event = login_event(session_id="S-NEVER")

    assert_error(client.post("/decide", json=event), 400, "UNKNOWN_SESSION")


def test_unknown_session_checked_for_money_events(client: TestClient) -> None:
    """The same for a money event."""
    event = transfer_event(session_id="S-NEVER")

    assert_error(client.post("/decide", json=event), 400, "UNKNOWN_SESSION")


def test_session_start_creates_the_session(client: TestClient) -> None:
    """After SESSION_START the session exists."""
    start_night(client, session_id="S-AUDIT")
    event = login_event(session_id="S-AUDIT")

    assert client.post("/decide", json=event).status_code == 200


# ---------------------------------------------------------------------------
# UNKNOWN_ACCOUNT
# ---------------------------------------------------------------------------


def test_money_event_for_an_unknown_account(client: TestClient) -> None:
    """Problem Statement 8.4: UNKNOWN_ACCOUNT."""
    start_night(client)
    event = transfer_event(account_id="A-NOT-OURS")

    assert_error(client.post("/decide", json=event), 400, "UNKNOWN_ACCOUNT")


def test_money_in_event_for_an_unknown_account(client: TestClient) -> None:
    """Money coming in is checked too."""
    start_night(client)
    event = envelope(
        2,
        "SALARY_CREDIT",
        customer=dict(CUSTOMER),
        account_id="A-NOT-OURS",
        amount=5000,
        source="ACME",
    )

    assert_error(client.post("/decide", json=event), 400, "UNKNOWN_ACCOUNT")


def test_internal_transfer_payee_must_be_a_known_account(client: TestClient) -> None:
    """On INTERNAL the payee is another A- account of the night."""
    start_night(client)
    event = transfer_event(rail="INTERNAL", counterparty={
        "account_id": "A-NOT-OURS",
        "bank": "Byte City Bank",
        "name": "Someone",
        "first_seen": None,
    })

    assert_error(client.post("/decide", json=event), 400, "UNKNOWN_ACCOUNT")


def test_internal_transfer_to_a_known_account_is_accepted(
    client: TestClient,
) -> None:
    """The INTERNAL payee check passes for a known account."""
    start_night(
        client,
        accounts=[
            {"account_id": "A-113", "customer_id": "C-113", "balance": 80000},
            {"account_id": "A-114", "customer_id": "C-114", "balance": 1000},
        ],
    )
    event = transfer_event(rail="INTERNAL", counterparty={
        "account_id": "A-114",
        "bank": "Byte City Bank",
        "name": "Someone",
        "first_seen": None,
    })

    response = client.post("/decide", json=event)

    assert response.status_code == 200


def test_external_payee_account_may_be_unknown(client: TestClient) -> None:
    """Only an INTERNAL payee has to be an A- account of the night."""
    start_night(client)
    event = transfer_event(rail="NPSB", counterparty={
        "account_id": "X-771",
        "bank": "Eastern Bank",
        "name": "Rakib Traders",
        "first_seen": None,
    })

    assert client.post("/decide", json=event).status_code == 200


# ---------------------------------------------------------------------------
# INVALID_FIELD -- types and impossible values
# ---------------------------------------------------------------------------


def test_non_integer_seq(client: TestClient) -> None:
    """seq is an integer."""
    start_night(client)
    event = login_event(seq="2")

    assert_error(client.post("/decide", json=event), 400, "INVALID_FIELD")


def test_zero_seq(client: TestClient) -> None:
    """seq runs from 1 to N."""
    start_night(client)
    event = login_event(seq=0)

    assert_error(client.post("/decide", json=event), 400, "INVALID_FIELD")


def test_negative_seq(client: TestClient) -> None:
    """A negative seq is impossible."""
    start_night(client)
    event = login_event(seq=-1)

    assert_error(client.post("/decide", json=event), 400, "INVALID_FIELD")


def test_boolean_seq(client: TestClient) -> None:
    """A boolean is not an integer (Rule Language 1.4)."""
    start_night(client)
    event = login_event(seq=True)

    assert_error(client.post("/decide", json=event), 400, "INVALID_FIELD")


def test_non_string_session_id(client: TestClient) -> None:
    """session_id is a string."""
    start_night(client)
    event = login_event(session_id=113)

    assert_error(client.post("/decide", json=event), 400, "INVALID_FIELD")


def test_empty_session_id(client: TestClient) -> None:
    """An empty session_id is not a session."""
    start_night(client)
    event = login_event(session_id="")

    assert_error(client.post("/decide", json=event), 400, "INVALID_FIELD")


@pytest.mark.parametrize(
    "ts",
    [
        "2026-13-10T22:30:00+06:00",
        "2026-12-32T22:30:00+06:00",
        "2026-12-10T25:30:00+06:00",
        "2026-12-10T22:61:00+06:00",
        "2026-12-10T22:30:61+06:00",
        "10-12-2026T22:30:00+06:00",
        "not-a-timestamp",
        "",
        12345,
        True,
    ],
)
def test_malformed_timestamp(client: TestClient, ts) -> None:
    """Problem Statement 8.4: a malformed timestamp is INVALID_FIELD.

    A timestamp that cannot be read as an instant, or that names a calendar
    date or clock time that does not exist, is malformed.
    """
    start_night(client)
    event = login_event(ts=ts)

    assert_error(client.post("/decide", json=event), 400, "INVALID_FIELD")


@pytest.mark.parametrize(
    "received_at",
    ["2026-13-10T22:30:00+06:00", "not-a-timestamp", 12345],
)
def test_malformed_received_at(client: TestClient, received_at) -> None:
    """received_at is a timestamp as well."""
    start_night(client)
    event = login_event(received_at=received_at)

    assert_error(client.post("/decide", json=event), 400, "INVALID_FIELD")


def test_received_at_earlier_than_ts_is_impossible(client: TestClient) -> None:
    """Problem Statement 7.2: "received_at ... Never earlier than ts".

    An earlier received_at is an impossible value, so it is INVALID_FIELD.
    """
    start_night(client)
    event = login_event(
        ts="2026-12-10T22:40:00+06:00",
        received_at="2026-12-10T22:39:00+06:00",
    )

    assert_error(client.post("/decide", json=event), 400, "INVALID_FIELD")


def test_received_at_equal_to_ts_is_allowed(client: TestClient) -> None:
    """received_at may equal ts; only "never earlier" is forbidden."""
    start_night(client)
    event = login_event(
        ts="2026-12-10T22:40:00+06:00",
        received_at="2026-12-10T22:40:00+06:00",
    )

    assert client.post("/decide", json=event).status_code == 200


def test_null_timestamp_is_missing_not_invalid(client: TestClient) -> None:
    """A null required field is MISSING_FIELD, not INVALID_FIELD.

    Problem Statement 8.4: MISSING_FIELD is "a required field is absent, or
    present with the value null"; INVALID_FIELD is "a field has the wrong
    type or an impossible value".
    """
    start_night(client)
    event = login_event(ts=None)

    assert_error(client.post("/decide", json=event), 400, "MISSING_FIELD")


@pytest.mark.parametrize("amount", [0, -1, -5000])
def test_non_positive_amount(client: TestClient, amount: int) -> None:
    """Problem Statement 7.4: amount is a positive whole number of Taka."""
    start_night(client)
    event = transfer_event(amount=amount)

    assert_error(client.post("/decide", json=event), 400, "INVALID_FIELD")


@pytest.mark.parametrize("amount", ["1000", 1000.5, True, [1000], {"a": 1}])
def test_non_integer_amount(client: TestClient, amount) -> None:
    """amount is an integer, and a boolean is not a number."""
    start_night(client)
    event = transfer_event(amount=amount)

    assert_error(client.post("/decide", json=event), 400, "INVALID_FIELD")


def test_unknown_rail(client: TestClient) -> None:
    """rail is one of NPSB, BEFTN, RTGS, INTERNAL."""
    start_night(client)
    event = transfer_event(rail="FLOATS")

    assert_error(client.post("/decide", json=event), 400, "INVALID_FIELD")


def test_unknown_customer_segment(client: TestClient) -> None:
    """segment is one of the six published values."""
    start_night(client)
    event = login_event()
    event["customer"]["segment"] = "ROCKET"

    assert_error(client.post("/decide", json=event), 400, "INVALID_FIELD")


def test_unknown_age_band(client: TestClient) -> None:
    """age_band is one of the five published values."""
    start_night(client)
    event = login_event()
    event["customer"]["age_band"] = "18"

    assert_error(client.post("/decide", json=event), 400, "INVALID_FIELD")


def test_negative_account_age_days(client: TestClient) -> None:
    """Days since the account was opened cannot be negative."""
    start_night(client)
    event = login_event()
    event["customer"]["account_age_days"] = -1

    assert_error(client.post("/decide", json=event), 400, "INVALID_FIELD")


def test_negative_avg_monthly_out(client: TestClient) -> None:
    """Average monthly outgoing amount can be 0, but not negative."""
    start_night(client)
    event = login_event()
    event["customer"]["avg_monthly_out"] = -1

    assert_error(client.post("/decide", json=event), 400, "INVALID_FIELD")


def test_success_must_be_a_boolean(client: TestClient) -> None:
    """Problem Statement 7.4: success is a boolean."""
    start_night(client)
    event = login_event(success="true")

    assert_error(client.post("/decide", json=event), 400, "INVALID_FIELD")


def test_customer_block_must_be_an_object(client: TestClient) -> None:
    """A customer that is not an object is INVALID_FIELD."""
    start_night(client)
    event = login_event(customer="C-113")

    assert_error(client.post("/decide", json=event), 400, "INVALID_FIELD")


def test_counterparty_block_must_be_an_object(client: TestClient) -> None:
    """A counterparty that is not an object is INVALID_FIELD."""
    start_night(client)
    event = transfer_event(counterparty="X-771")

    assert_error(client.post("/decide", json=event), 400, "INVALID_FIELD")


def test_counterparty_first_seen_must_be_a_date_or_null(
    client: TestClient,
) -> None:
    """first_seen is a date or null."""
    start_night(client)
    event = transfer_event()
    event["counterparty"]["first_seen"] = 12345

    assert_error(client.post("/decide", json=event), 400, "INVALID_FIELD")


def test_memo_must_be_a_string_when_present(client: TestClient) -> None:
    """memo is free text."""
    start_night(client)
    event = transfer_event(memo=123)

    assert_error(client.post("/decide", json=event), 400, "INVALID_FIELD")


def test_memo_may_be_absent(client: TestClient) -> None:
    """memo is the one optional field (Problem Statement 7.3)."""
    start_night(client)
    event = transfer_event()

    assert "memo" not in event
    assert client.post("/decide", json=event).status_code == 200


def test_memo_may_be_null(client: TestClient) -> None:
    """memo may be absent or null."""
    start_night(client)
    event = transfer_event(memo=None)

    assert client.post("/decide", json=event).status_code == 200


def test_unknown_entry_mode(client: TestClient) -> None:
    """entry_mode is ONLINE or POS."""
    start_night(client)
    event = envelope(
        2,
        "CARD_TXN",
        customer=dict(CUSTOMER),
        account_id="A-113",
        amount=500,
        card_id="CARD-1",
        merchant=dict(MERCHANT),
        entry_mode="TELEPATHY",
    )

    assert_error(client.post("/decide", json=event), 400, "INVALID_FIELD")


def test_unknown_verdict(client: TestClient) -> None:
    """verdict is FRAUD or LEGIT."""
    start_night(client)
    event = envelope(2, "ANALYST_VERDICT", ref_seq=1, verdict="MAYBE")

    assert_error(client.post("/decide", json=event), 400, "INVALID_FIELD")


def test_non_integer_ref_seq(client: TestClient) -> None:
    """ref_seq is an integer."""
    start_night(client)
    event = envelope(2, "ANALYST_VERDICT", ref_seq="1", verdict="FRAUD")

    assert_error(client.post("/decide", json=event), 400, "INVALID_FIELD")


# ---------------------------------------------------------------------------
# An invalid event changes nothing
# ---------------------------------------------------------------------------


def test_invalid_event_does_not_take_its_seq(client: TestClient) -> None:
    """Problem Statement 8.4: a 400 "does not take its seq's turn"."""
    start_night(client)

    # seq 2 is rejected.
    bad = client.post("/decide", json=login_event(seq=2, success="yes"))
    assert bad.status_code == 400

    # The grader later sends a valid event with the same seq.
    good = client.post("/decide", json=login_event(seq=2))
    assert good.status_code == 200
    assert good.json()["decision"] == "ACK"


def test_invalid_event_changes_no_state(client: TestClient) -> None:
    """Problem Statement 8.4: a 400 "changes no state, is not stored"."""
    from app.main import store

    start_night(client)
    before = store.get("S-AUDIT")
    assert before is not None
    balance_before = before.balance_of("A-113")

    bad = client.post("/decide", json=transfer_event(seq=2, amount=-1))
    assert bad.status_code == 400

    after = store.get("S-AUDIT")
    assert after is not None
    assert after.balance_of("A-113") == balance_before
    assert 2 not in after.responses


def test_invalid_event_is_not_stored_as_a_response(client: TestClient) -> None:
    """The failed seq leaves no stored response behind."""
    from app.main import store

    start_night(client)
    client.post("/decide", json=login_event(seq=2, success="yes"))

    session = store.get("S-AUDIT")
    assert session is not None
    assert 2 not in session.responses
    # And it is not in the history either.
    assert 2 not in [event.seq for event in session.history.events]


def test_session_start_with_a_bad_config_is_rejected(
    client: TestClient,
) -> None:
    """A malformed config is a 400, not a 422."""
    event = session_start()
    del event["config"]["accounts"]

    assert_error(client.post("/decide", json=event), 400, "MISSING_FIELD")


def test_config_balance_must_be_an_integer(client: TestClient) -> None:
    """The opening balance in config.accounts is a whole number of Taka."""
    event = session_start(
        accounts=[{"account_id": "A-113", "customer_id": "C-113", "balance": "80000"}]
    )

    assert_error(client.post("/decide", json=event), 400, "INVALID_FIELD")


def test_config_balance_of_zero_is_allowed(client: TestClient) -> None:
    """Zero is a whole number, so it is a valid opening balance."""
    event = session_start(
        accounts=[{"account_id": "A-113", "customer_id": "C-113", "balance": 0}]
    )

    assert client.post("/decide", json=event).status_code == 200


def test_session_start_with_a_malformed_night_end(client: TestClient) -> None:
    """night_start and night_end are timestamps."""
    event = session_start()
    event["config"]["night_end"] = "tomorrow"

    assert_error(client.post("/decide", json=event), 400, "INVALID_FIELD")


def test_ruleset_with_a_missing_rule_field(client: TestClient) -> None:
    """A rule needs id, priority, enabled and text."""
    start_night(client)
    event = envelope(
        2,
        "RULES_UPDATE",
        rules={
            "version": "R-2",
            "default": {"decision": "APPROVE", "reason": "NONE"},
            "rules": [{"id": "R-1", "priority": 10, "enabled": True}],
        },
    )

    assert_error(client.post("/decide", json=event), 400, "MISSING_FIELD")
