"""TASK 1 -- API contract audit.

Covers Problem Statement 5 (the two endpoints) and 8.1 / 8.2 (the response
schema).  Every expectation here comes from the specification text; none of
it is copied from the implementation.
"""

from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient

from audit_helpers import (
    ACK_RESPONSE_FIELDS,
    MONEY_RESPONSE_FIELDS,
    envelope,
    login_event,
    session_start,
    start_night,
    transfer_event,
)


# ---------------------------------------------------------------------------
# GET /health
# ---------------------------------------------------------------------------


def test_health_returns_200_with_status_ok(client: TestClient) -> None:
    """Problem Statement 5: GET /health returns {"status":"ok"} with HTTP 200."""
    response = client.get("/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_health_body_is_json_object(client: TestClient) -> None:
    """The body is a JSON object, and it carries exactly the one field."""
    response = client.get("/health")

    assert response.headers["content-type"].startswith("application/json")
    body = response.json()
    assert isinstance(body, dict)
    assert set(body) == {"status"}
    assert isinstance(body["status"], str)


def test_health_is_idempotent_and_repeatable(client: TestClient) -> None:
    """The grader polls health; every call answers the same thing."""
    for _ in range(5):
        response = client.get("/health")
        assert response.status_code == 200
        assert response.json() == {"status": "ok"}


def test_health_does_not_create_a_session(client: TestClient) -> None:
    """A health check must not touch the night's state."""
    from app.main import store

    client.get("/health")

    assert store.all_sessions() == []


def test_health_rejects_wrong_methods(client: TestClient) -> None:
    """Only GET is defined for /health."""
    response = client.post("/health")

    assert response.status_code == 405


def test_unknown_route_is_not_found(client: TestClient) -> None:
    """The service exposes exactly two endpoints."""
    response = client.post("/nope", json={})

    assert response.status_code == 404


# ---------------------------------------------------------------------------
# POST /decide -- method and transport
# ---------------------------------------------------------------------------


def test_decide_is_a_post_route(client: TestClient) -> None:
    """POST /decide is the only way in; GET is not defined."""
    start_night(client)

    response = client.get("/decide")

    assert response.status_code == 405


def test_decide_answers_json(client: TestClient) -> None:
    """Every answer is a JSON object."""
    start_night(client)
    response = client.post("/decide", json=login_event())

    assert response.headers["content-type"].startswith("application/json")
    assert isinstance(response.json(), dict)


# ---------------------------------------------------------------------------
# POST /decide -- response schema for a non-money event
# ---------------------------------------------------------------------------


def test_non_money_event_response_fields(client: TestClient) -> None:
    """Problem Statement 8.2: a non-money event answers exactly these four."""
    start_night(client)
    response = client.post("/decide", json=login_event())

    assert response.status_code == 200
    body = response.json()
    assert set(body) == ACK_RESPONSE_FIELDS
    assert body["decision"] == "ACK"
    assert body["reason_codes"] == ["NONE"]
    assert body["matched_rules"] == []
    assert body["actions"] == []


def test_non_money_event_field_types(client: TestClient) -> None:
    """decision is a string, the rest are arrays of the right kind."""
    start_night(client)
    body = client.post("/decide", json=login_event()).json()

    assert isinstance(body["decision"], str)
    assert isinstance(body["reason_codes"], list)
    assert isinstance(body["matched_rules"], list)
    assert isinstance(body["actions"], list)
    assert all(isinstance(code, str) for code in body["reason_codes"])
    assert all(isinstance(rule_id, str) for rule_id in body["matched_rules"])


def test_unknown_event_fields_are_ignored(client: TestClient) -> None:
    """Problem Statement 7.2: "Fields that are not listed in this document may
    appear on any event.  Ignore them." """
    start_night(client)
    event = login_event()
    event["some_future_field"] = {"anything": 1}

    response = client.post("/decide", json=event)

    assert response.status_code == 200
    assert response.json()["decision"] == "ACK"


# ---------------------------------------------------------------------------
# POST /decide -- response schema for a money event
# ---------------------------------------------------------------------------


def test_money_event_response_fields(client: TestClient) -> None:
    """A money event carries the full schema, including balance_after."""
    start_night(client)
    response = client.post("/decide", json=transfer_event())

    assert response.status_code == 200
    body = response.json()
    assert set(body) == MONEY_RESPONSE_FIELDS
    assert body["decision"] in {"APPROVE", "HOLD", "DECLINE"}
    assert isinstance(body["reason_codes"], list)
    assert isinstance(body["matched_rules"], list)
    assert isinstance(body["actions"], list)
    assert isinstance(body["balance_after"], int)
    assert not isinstance(body["balance_after"], bool)
    assert isinstance(body["facts"], dict)
    assert isinstance(body["explanation"], str)
    assert body["explanation"]


def test_money_event_decision_is_uppercase_enum(client: TestClient) -> None:
    """Problem Statement 8.2: enum values match exactly, upper case."""
    start_night(client)
    body = client.post("/decide", json=transfer_event()).json()

    assert body["decision"] in {"APPROVE", "HOLD", "DECLINE", "ACK"}
    assert body["decision"] == body["decision"].upper()


def test_money_event_balance_after_is_the_available_balance(
    client: TestClient,
) -> None:
    """balance_after is what is left after the event."""
    start_night(client, accounts=[{"account_id": "A-113", "customer_id": "C-113", "balance": 80000}])
    body = client.post("/decide", json=transfer_event(amount=15000)).json()

    assert body["balance_after"] == 65000


def test_money_in_event_response(client: TestClient) -> None:
    """Money coming in is always APPROVE with ["NONE"] and no rules."""
    start_night(client)
    event = envelope(
        2,
        "SALARY_CREDIT",
        customer=dict(
            {
                "id": "C-113",
                "segment": "SALARIED",
                "age_band": "26-35",
                "account_age_days": 1460,
                "last_active_days": 1,
                "avg_monthly_out": 30000,
                "home_geo": "Rajshahi",
            }
        ),
        account_id="A-113",
        amount=5000,
        source="ACME LTD",
    )
    response = client.post("/decide", json=event)

    assert response.status_code == 200
    body = response.json()
    assert body["decision"] == "APPROVE"
    assert body["reason_codes"] == ["NONE"]
    assert body["matched_rules"] == []
    assert body["actions"] == []
    assert body["balance_after"] == 85000


def test_actions_is_empty_when_nothing_is_frozen(client: TestClient) -> None:
    """Problem Statement 8.2: actions is [] unless a FREEZE happened."""
    start_night(client)
    body = client.post("/decide", json=transfer_event()).json()

    assert body["actions"] == []


def test_freeze_action_shape(client: TestClient) -> None:
    """A FREEZE action is {"type":"FREEZE","account_id":<id>}."""
    from audit_helpers import CUSTOMER

    rules = [
        {
            "id": "R-FREEZE",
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

    body = client.post("/decide", json=transfer_event(amount=15000)).json()

    assert body["decision"] == "DECLINE"
    assert body["actions"] == [{"type": "FREEZE", "account_id": "A-113"}]
    assert body["reason_codes"] == ["ACCOUNT_TAKEOVER"]


def test_facts_object_only_holds_fact_names(client: TestClient) -> None:
    """The facts map is keyed by fact names and holds JSON values."""
    start_night(client)
    body = client.post("/decide", json=transfer_event()).json()

    for key, value in body["facts"].items():
        assert isinstance(key, str)
        assert value is None or isinstance(value, (int, float, str, bool, list, dict))
        assert not isinstance(value, float) or isinstance(value, bool)


def test_response_never_carries_an_error_key_on_success(
    client: TestClient,
) -> None:
    """A successful answer has no "error" key in it."""
    start_night(client)
    body = client.post("/decide", json=login_event()).json()

    assert "error" not in body


def test_every_documented_response_field_is_present_for_money_events(
    client: TestClient,
) -> None:
    """No graded field is missing from a money response."""
    start_night(client)
    body = client.post("/decide", json=transfer_event()).json()

    for field in MONEY_RESPONSE_FIELDS:
        assert field in body, f"missing {field}"


def test_session_end_answers_the_plain_ack(client: TestClient) -> None:
    """SESSION_END is a non-money event."""
    start_night(client)
    response = client.post(
        "/decide",
        json=envelope(
            3,
            "SESSION_END",
            ts="2026-12-10T22:50:00+06:00",
            received_at="2026-12-10T22:50:00+06:00",
        ),
    )

    assert response.status_code == 200
    assert set(response.json()) == ACK_RESPONSE_FIELDS


def test_the_service_survives_a_failed_request(client: TestClient) -> None:
    """A 400 leaves the service healthy and the night usable."""
    start_night(client)

    # `success` must be a boolean (Problem Statement 7.4).
    bad = client.post("/decide", json=login_event(seq=2, success="yes"))
    assert bad.status_code == 400
    assert bad.json() == {"error": "INVALID_FIELD"}

    good = client.post("/decide", json=login_event(seq=2))
    assert good.status_code == 200
    assert good.json()["decision"] == "ACK"
