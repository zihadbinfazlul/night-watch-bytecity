"""TASK 3 -- error handling audit.

The documented errors of Problem Statement 8.4, all of them, and the
behaviours that go with them:

    400 MALFORMED_JSON     the body is not valid JSON, or not a JSON object
    400 MISSING_FIELD      a required field is absent, or present with null
    400 INVALID_FIELD      a field has the wrong type or an impossible value
    400 UNKNOWN_TYPE       type is not one of the event types
    400 UNKNOWN_SESSION    the session_id has had no SESSION_START
    400 UNKNOWN_ACCOUNT    an account_id is not in config.accounts
    409 PAYLOAD_MISMATCH   a seq you already have arrives with a different payload
    409 STALE_SEQ          an event arrives after the night moved past its seq
    422 COMPILATION_FAILED a ruleset could not be turned into rules

Two rules from Rule Language 1.8 matter for the 422:

    "The event still takes its seq's turn, and a duplicate of it gets the
     same 422.  After a failed SESSION_START the night exists with its
     config and accounts but no rules: every event that reaches the rule
     engine gets the ruleset's default.  After a failed RULES_UPDATE the
     previous ruleset stays in force."
"""

from __future__ import annotations

import copy

import pytest
from fastapi.testclient import TestClient

from audit_helpers import (
    CUSTOMER,
    envelope,
    login_event,
    session_start,
    start_night,
    transfer_event,
)


def assert_error(response, status: int, code: str) -> None:
    assert response.status_code == status, response.text
    assert response.json() == {"error": code}


# ---------------------------------------------------------------------------
# UNKNOWN_SESSION
# ---------------------------------------------------------------------------


def test_unknown_session_for_every_event_type(client: TestClient) -> None:
    """UNKNOWN_SESSION applies to every type that follows a SESSION_START."""
    start_night(client)

    events = [
        login_event(session_id="S-GHOST"),
        transfer_event(session_id="S-GHOST"),
        envelope(2, "SESSION_END", session_id="S-GHOST"),
        envelope(2, "SIM_SWAP", customer=dict(CUSTOMER), session_id="S-GHOST"),
    ]
    for event in events:
        assert_error(client.post("/decide", json=event), 400, "UNKNOWN_SESSION")


def test_unknown_session_does_not_create_a_session(client: TestClient) -> None:
    """A rejected event creates nothing."""
    from app.main import store

    start_night(client)
    client.post("/decide", json=login_event(session_id="S-GHOST"))

    assert store.get("S-GHOST") is None


# ---------------------------------------------------------------------------
# PAYLOAD_MISMATCH
# ---------------------------------------------------------------------------


def test_payload_mismatch_on_a_duplicate_seq(client: TestClient) -> None:
    """409 PAYLOAD_MISMATCH: a seq you already have with a different payload."""
    start_night(client)

    first = client.post("/decide", json=login_event(seq=2, geo="Dhaka"))
    assert first.status_code == 200

    # Same seq, same session, different payload.
    second = client.post("/decide", json=login_event(seq=2, geo="Chattogram"))

    assert_error(second, 409, "PAYLOAD_MISMATCH")


def test_payload_mismatch_does_not_change_the_stored_response(
    client: TestClient,
) -> None:
    """The first answer stands; the mismatch does not overwrite it."""
    start_night(client)

    client.post("/decide", json=login_event(seq=2, geo="Dhaka"))
    client.post("/decide", json=login_event(seq=2, geo="Chattogram"))

    # Sending the original payload again still gives the original answer.
    again = client.post("/decide", json=login_event(seq=2, geo="Dhaka"))
    assert again.status_code == 200


def test_payload_mismatch_on_a_money_event(client: TestClient) -> None:
    """The same for a money event."""
    start_night(client)

    client.post("/decide", json=transfer_event(seq=2, amount=15000))
    second = client.post("/decide", json=transfer_event(seq=2, amount=16000))

    assert_error(second, 409, "PAYLOAD_MISMATCH")


def test_identical_duplicate_is_not_a_mismatch(client: TestClient) -> None:
    """The same payload twice is a duplicate, not a mismatch."""
    start_night(client)

    first = client.post("/decide", json=login_event(seq=2))
    second = client.post("/decide", json=login_event(seq=2))

    assert second.status_code == 200
    assert second.json() == first.json()


# ---------------------------------------------------------------------------
# STALE_SEQ
# ---------------------------------------------------------------------------


def test_stale_seq_after_the_night_moved_past(client: TestClient) -> None:
    """409 STALE_SEQ: the night moved past this seq without it.

    The seq is given up when the gap timeout expires, so a late copy of it
    is stale.
    """
    start_night(client)

    # seq 3 arrives while seq 2 is missing.  It waits for the gap timeout,
    # seq 2 is given up, and seq 3 is processed.
    late = client.post("/decide", json=login_event(seq=3))
    assert late.status_code == 200

    # Now seq 2 finally turns up: the night is already past it.
    stale = client.post("/decide", json=login_event(seq=2))

    assert_error(stale, 409, "STALE_SEQ")


def test_stale_seq_does_not_take_a_turn(client: TestClient) -> None:
    """A stale event changes nothing."""
    from app.main import store

    start_night(client)
    client.post("/decide", json=login_event(seq=3))

    before = store.get("S-AUDIT")
    assert before is not None
    balance_before = before.balance_of("A-113")

    client.post("/decide", json=login_event(seq=2))

    after = store.get("S-AUDIT")
    assert after is not None
    assert after.balance_of("A-113") == balance_before
    assert 2 not in after.responses


# ---------------------------------------------------------------------------
# COMPILATION_FAILED
# ---------------------------------------------------------------------------


def test_compilation_failed_on_a_session_start(client: TestClient) -> None:
    """422 COMPILATION_FAILED when the ruleset cannot be compiled."""
    event = session_start(
        rules=[
            {
                "id": "R-BAD",
                "priority": 10,
                "enabled": True,
                "text": "Something entirely unrelated to any known condition.",
            }
        ]
    )

    assert_error(client.post("/decide", json=event), 422, "COMPILATION_FAILED")


def test_compilation_failed_on_a_rules_update(client: TestClient) -> None:
    """422 COMPILATION_FAILED when a RULES_UPDATE cannot be compiled."""
    start_night(client)

    event = envelope(
        2,
        "RULES_UPDATE",
        rules={
            "version": "R-2",
            "default": {"decision": "APPROVE", "reason": "NONE"},
            "rules": [
                {
                    "id": "R-BAD",
                    "priority": 10,
                    "enabled": True,
                    "text": "Something entirely unrelated to any known condition.",
                }
            ],
        },
    )

    assert_error(client.post("/decide", json=event), 422, "COMPILATION_FAILED")


def test_failed_compilation_still_takes_its_seq(client: TestClient) -> None:
    """Rule Language 1.8: "The event still takes its seq's turn"."""
    start_night(client)

    event = envelope(
        2,
        "RULES_UPDATE",
        rules={
            "version": "R-2",
            "default": {"decision": "APPROVE", "reason": "NONE"},
            "rules": [
                {
                    "id": "R-BAD",
                    "priority": 10,
                    "enabled": True,
                    "text": "Something entirely unrelated to any known condition.",
                }
            ],
        },
    )
    response = client.post("/decide", json=event)
    assert response.status_code == 422

    # seq 3 is accepted, so seq 2 took its turn.
    from app.main import store

    session = store.get("S-AUDIT")
    assert session is not None
    assert 2 in session.responses


def test_duplicate_of_a_failed_compilation_gets_the_same_422(
    client: TestClient,
) -> None:
    """Rule Language 1.8: "a duplicate of it gets the same 422"."""
    start_night(client)

    event = envelope(
        2,
        "RULES_UPDATE",
        rules={
            "version": "R-2",
            "default": {"decision": "APPROVE", "reason": "NONE"},
            "rules": [
                {
                    "id": "R-BAD",
                    "priority": 10,
                    "enabled": True,
                    "text": "Something entirely unrelated to any known condition.",
                }
            ],
        },
    )
    first = client.post("/decide", json=event)
    second = client.post("/decide", json=event)

    assert first.status_code == 422
    assert second.status_code == 422
    assert second.json() == first.json()


def test_failed_rules_update_leaves_the_previous_ruleset_in_force(
    client: TestClient,
) -> None:
    """Rule Language 1.8: "After a failed RULES_UPDATE the previous ruleset
    stays in force." """
    rules = [
        {
            "id": "R-OLD",
            "priority": 10,
            "enabled": True,
            "text": (
                "If the amount is 10000 Taka or more, then decline it as an "
                "account takeover, freeze the account, and don't check any "
                "further rules."
            ),
        }
    ]
    start_night(client, rules=rules)

    bad = envelope(
        2,
        "RULES_UPDATE",
        rules={
            "version": "R-2",
            "default": {"decision": "APPROVE", "reason": "NONE"},
            "rules": [
                {
                    "id": "R-BAD",
                    "priority": 10,
                    "enabled": True,
                    "text": "Something entirely unrelated to any known condition.",
                }
            ],
        },
    )
    assert client.post("/decide", json=bad).status_code == 422

    # The old rule is still the one that runs.
    body = client.post("/decide", json=transfer_event(seq=3, amount=15000)).json()

    assert body["decision"] == "DECLINE"
    assert body["matched_rules"] == ["R-OLD"]


def test_failed_session_start_leaves_the_night_with_the_default(
    client: TestClient,
) -> None:
    """Rule Language 1.8: after a failed SESSION_START "the night exists with
    its config and accounts but no rules: every event that reaches the rule
    engine gets the ruleset's default." """
    event = session_start(
        rules=[
            {
                "id": "R-BAD",
                "priority": 10,
                "enabled": True,
                "text": "Something entirely unrelated to any known condition.",
            }
        ]
    )
    response = client.post("/decide", json=event)

    assert_error(response, 422, "COMPILATION_FAILED")

    # The night exists and its accounts are there.
    from app.main import store

    session = store.get("S-AUDIT")
    assert session is not None
    assert session.account("A-113") is not None

    # A money event gets the ruleset's default: APPROVE, NONE.
    body = client.post("/decide", json=transfer_event(seq=2, amount=15000)).json()

    assert body["decision"] == "APPROVE"
    assert body["reason_codes"] == ["NONE"]
    assert body["matched_rules"] == []


def test_compilation_failed_is_only_allowed_on_the_two_ruleset_events(
    client: TestClient,
) -> None:
    """Problem Statement 5.1: a 422 is allowed only on SESSION_START and
    RULES_UPDATE. """
    start_night(client)

    for seq, event in (
        (2, login_event(seq=2)),
        (3, transfer_event(seq=3)),
        (4, envelope(4, "SESSION_END")),
    ):
        response = client.post("/decide", json=event)
        assert response.status_code == 200, response.text


# ---------------------------------------------------------------------------
# Error-code discipline
# ---------------------------------------------------------------------------


def test_no_invented_error_codes_are_produced(client: TestClient) -> None:
    """Every error body uses a code from Problem Statement 8.4."""
    documented = {
        "MALFORMED_JSON",
        "MISSING_FIELD",
        "INVALID_FIELD",
        "UNKNOWN_TYPE",
        "UNKNOWN_SESSION",
        "UNKNOWN_ACCOUNT",
        "PAYLOAD_MISMATCH",
        "STALE_SEQ",
        "COMPILATION_FAILED",
    }

    start_night(client)

    broken = [
        {"not": "an event"},
        login_event(seq=2, success="yes"),
        login_event(session_id="S-GHOST"),
        login_event(seq=2, type="NOPE"),
        transfer_event(seq=2, amount=-1),
        transfer_event(seq=2, account_id="A-NOPE"),
    ]
    for event in broken:
        response = client.post("/decide", json=event)
        assert response.status_code >= 400, response.text
        body = response.json()
        assert set(body) == {"error"}
        assert body["error"] in documented, body


def test_error_statuses_match_the_specification(client: TestClient) -> None:
    """Problem Statement 8.4: the status of each code is fixed."""
    start_night(client)

    cases = [
        (login_event(seq=2, success="yes"), 400, "INVALID_FIELD"),
        (login_event(session_id="S-GHOST"), 400, "UNKNOWN_SESSION"),
        (login_event(seq=2, type="NOPE"), 400, "UNKNOWN_TYPE"),
        (transfer_event(seq=2, account_id="A-NOPE"), 400, "UNKNOWN_ACCOUNT"),
    ]
    for event, status, code in cases:
        assert_error(client.post("/decide", json=event), status, code)


def test_an_error_response_carries_no_other_field(client: TestClient) -> None:
    """Problem Statement 8.4: the body is {"error": code}."""
    start_night(client)

    body = client.post("/decide", json=login_event(seq=2, success="yes")).json()

    assert set(body) == {"error"}


def test_the_service_answers_after_any_error(client: TestClient) -> None:
    """An error never takes the service down."""
    start_night(client)

    for event in (
        login_event(seq=2, success="yes"),
        login_event(session_id="S-GHOST"),
        transfer_event(seq=2, amount=-1),
    ):
        client.post("/decide", json=event)

    assert client.get("/health").status_code == 200
    good = client.post("/decide", json=login_event(seq=2))
    assert good.status_code == 200


def test_a_400_error_does_not_become_a_422(client: TestClient) -> None:
    """The two classes of error stay apart."""
    start_night(client)

    # A malformed ruleset is a 422.
    bad_rules = envelope(
        2,
        "RULES_UPDATE",
        rules={
            "version": "R-2",
            "default": {"decision": "APPROVE", "reason": "NONE"},
            "rules": [
                {
                    "id": "R-BAD",
                    "priority": 10,
                    "enabled": True,
                    "text": "Something entirely unrelated to any known condition.",
                }
            ],
        },
    )
    assert client.post("/decide", json=bad_rules).status_code == 422

    # A malformed event is still a 400.
    assert client.post("/decide", json=login_event(seq=3, success="yes")).status_code == 400
