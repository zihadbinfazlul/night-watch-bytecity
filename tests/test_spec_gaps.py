"""The finalisation audit: tests for the gaps the specification audit found.

Each test here corresponds to a real defect that was found by reading the
official documents against the implementation:

  * `f.new_device` and `f.tr_max_60m` were missing from the keyword table.
  * "whether the payee is a confirmed fraudster" did not compile, because
    the compiler split the phrase at its inner "is".
  * `counterparty.confirmed_fraud` and
    `counterparty.mins_since_beneficiary_add` were read but never written,
    so both facts always came back missing.
  * A malformed ruleset crashed the service instead of answering 422.
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.engine.compiler import CompilationError, compile_rule_text, compile_ruleset
from app.engine.lexicon import BUILTIN_PHRASES, FEATURE_PHRASES

from audit_helpers import CUSTOMER, COUNTERPARTY, envelope, session_start

CUSTOMER_BLOCK = dict(CUSTOMER)


# ---------------------------------------------------------------------------
# 1. The keyword table is complete
# ---------------------------------------------------------------------------


def test_the_keyword_table_has_every_documented_keyword() -> None:
    """Every keyword of Rule Language Section 2 must be reachable."""
    known = {keyword for keyword, _ in FEATURE_PHRASES}
    known |= {keyword for keyword, _ in BUILTIN_PHRASES}

    expected = {
        # The two that were missing.
        "f.new_device",
        "f.tr_max_60m",
        # A sample of the rest, to catch a table that loses entries.
        "f.agents_90m",
        "f.bills_20m",
        "f.card_max_120m",
        "f.cashouts_10m",
        "f.cp_senders_30m",
        "f.last_memo",
        "f.last_out_memo",
        "f.last_reset_method",
        "f.mins_since_sim_swap",
        "f.out_count_10m",
        "f.out_sum_30m_inc",
        "f.payers_60m",
        "f.senders_15m",
        "f.senders_to_cp_60m",
        "f.small_card_10m",
        "f.tr_max_60m",
    }
    assert expected <= known, sorted(expected - known)


@pytest.mark.parametrize(
    "text, expected_fact",
    [
        (
            "If the new device of the last device change is D-2, then decline it "
            "as mule activity, and don't check any further rules.",
            "f.new_device",
        ),
        (
            "If the largest transfer on the same account in the 60 minutes "
            "before is 100 or more, then decline it as mule activity, and "
            "don't check any further rules.",
            "f.tr_max_60m",
        ),
    ],
)
def test_the_new_features_compile(text: str, expected_fact: str) -> None:
    rule = compile_rule_text("R-NEW", text)
    assert rule.when["fact"] == expected_fact, rule.when


# ---------------------------------------------------------------------------
# 2. A fact phrase that contains a comparison word
# ---------------------------------------------------------------------------


def test_a_boolean_fact_phrase_that_contains_is_compiles() -> None:
    """"whether the payee is a confirmed fraudster" contains "is".

    The compiler used to split the phrase at that inner "is" and read the
    fact as "event.whether the payee".
    """
    rule = compile_rule_text(
        "R-FRAUD",
        "If whether the payee is a confirmed fraudster is true, then decline it "
        "as mule activity, and don't check any further rules.",
    )

    assert rule.when["fact"] == "counterparty.confirmed_fraud", rule.when
    assert rule.when["op"] == "eq", rule.when
    assert rule.when["value"] is True, rule.when


def test_a_boolean_fact_phrase_with_equals_compiles() -> None:
    rule = compile_rule_text(
        "R-NEW",
        "If whether the payee is new equals true, then decline it as mule "
        "activity, and don't check any further rules.",
    )

    assert rule.when["fact"] == "counterparty.is_new", rule.when
    assert rule.when["value"] is True, rule.when


def test_a_more_specific_operator_still_wins_over_the_bare_is() -> None:
    """"the amount is at least 50000" must read "at least", not "is".

    This is the case the exact-fact preference must not break.
    """
    rule = compile_rule_text(
        "R-AMT",
        "If the amount is at least 50000 Taka, then decline it as an account "
        "takeover, and don't check any further rules.",
    )

    assert rule.when["fact"] == "event.amount", rule.when
    assert rule.when["op"] == "gte", rule.when
    assert rule.when["value"] == 50000, rule.when


# ---------------------------------------------------------------------------
# 3. The two session-derived built-in facts
# ---------------------------------------------------------------------------


def _start_night(client: TestClient, rules: dict, session_id: str = "S-FACTS") -> None:
    event = session_start(session_id=session_id)
    event["config"]["rules"] = rules
    response = client.post("/decide", json=event)
    assert response.status_code == 200, response.json()


def _beneficiary_add(seq: int, session_id: str = "S-FACTS", ts: str = "2026-12-10T23:00:00+06:00") -> dict:
    return {
        "session_id": session_id,
        "seq": seq,
        "type": "BENEFICIARY_ADD",
        "ts": ts,
        "received_at": ts,
        "customer": dict(CUSTOMER_BLOCK),
        "beneficiary": {
            "account_id": "X-771",
            "bank": "Eastern Bank",
            "name": "Rakib Traders",
        },
    }


def _transfer(seq: int, session_id: str = "S-FACTS", ts: str = "2026-12-10T23:10:00+06:00") -> dict:
    counterparty = dict(COUNTERPARTY)
    counterparty["account_id"] = "X-771"
    return {
        "session_id": session_id,
        "seq": seq,
        "type": "TRANSFER",
        "ts": ts,
        "received_at": ts,
        "customer": dict(CUSTOMER_BLOCK),
        "account_id": "A-113",
        "rail": "NPSB",
        "device_id": "D-ff02",
        "geo": "Dhaka",
        "counterparty": counterparty,
        "amount": 15000,
        "memo": "invest bonus",
    }


def test_the_minutes_since_a_beneficiary_add_is_read(client: TestClient) -> None:
    """The fact was read but never written, so it always came back missing."""
    rules = {
        "version": "R-1",
        "default": {"decision": "APPROVE", "reason": "NONE"},
        "rules": [
            {
                "id": "R-BEN",
                "priority": 1,
                "enabled": True,
                "text": (
                    "If the minutes since the payee was added as a beneficiary "
                    "is 60 minutes ago or less, then decline it as mule "
                    "activity, and don't check any further rules."
                ),
            }
        ],
    }
    _start_night(client, rules)

    response = client.post("/decide", json=_beneficiary_add(2))
    assert response.status_code == 200, response.json()

    response = client.post("/decide", json=_transfer(3))
    body = response.json()
    assert response.status_code == 200, body

    # 23:00 to 23:10 is exactly 10 minutes.
    assert body["facts"]["counterparty.mins_since_beneficiary_add"] == 10, body
    assert body["decision"] == "DECLINE", body
    assert body["reason_codes"] == ["MULE_ACTIVITY"], body
    assert body["matched_rules"] == ["R-BEN"], body


def test_the_minutes_since_a_beneficiary_add_is_missing_when_never_added(
    client: TestClient,
) -> None:
    rules = {
        "version": "R-1",
        "default": {"decision": "APPROVE", "reason": "NONE"},
        "rules": [
            {
                "id": "R-BEN",
                "priority": 1,
                "enabled": True,
                "text": (
                    "If the minutes since the payee was added as a beneficiary "
                    "is 60 minutes ago or less, then decline it as mule "
                    "activity, and don't check any further rules."
                ),
            }
        ],
    }
    _start_night(client, rules)

    response = client.post("/decide", json=_transfer(2))
    body = response.json()
    assert response.status_code == 200, body

    assert body["facts"]["counterparty.mins_since_beneficiary_add"] is None, body
    assert body["decision"] == "APPROVE", body


def test_the_confirmed_fraud_payee_is_read_after_a_fraud_verdict(
    client: TestClient,
) -> None:
    """A FRAUD verdict marks the payee; the next transfer sees it."""
    rules = {
        "version": "R-1",
        "default": {"decision": "APPROVE", "reason": "NONE"},
        "rules": [
            {
                "id": "R-FRAUD",
                "priority": 1,
                "enabled": True,
                "text": (
                    "If whether the payee is a confirmed fraudster is true, "
                    "then decline it as mule activity, and don't check any "
                    "further rules."
                ),
            }
        ],
    }
    _start_night(client, rules)

    response = client.post("/decide", json=_transfer(2))
    body = response.json()
    assert body["facts"]["counterparty.confirmed_fraud"] is False, body
    assert body["decision"] == "APPROVE", body

    verdict = {
        "session_id": "S-FACTS",
        "seq": 3,
        "type": "ANALYST_VERDICT",
        "ts": "2026-12-10T23:20:00+06:00",
        "received_at": "2026-12-10T23:20:00+06:00",
        "ref_seq": 2,
        "verdict": "FRAUD",
    }
    response = client.post("/decide", json=verdict)
    assert response.status_code == 200, response.json()

    response = client.post("/decide", json=_transfer(4, ts="2026-12-10T23:30:00+06:00"))
    body = response.json()
    assert body["facts"]["counterparty.confirmed_fraud"] is True, body
    assert body["decision"] == "DECLINE", body
    assert body["reason_codes"] == ["MULE_ACTIVITY"], body


# ---------------------------------------------------------------------------
# 4. A malformed ruleset must be a 422, never a crash
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "ruleset",
    [
        pytest.param({"version": "R", "default": {"decision": "APPROVE", "reason": "NONE"}, "rules": ["oops"]}, id="rule-is-a-string"),
        pytest.param({"version": "R", "default": "oops", "rules": []}, id="default-is-a-string"),
        pytest.param({"version": "R", "default": {"decision": "APPROVE", "reason": "NONE"}, "rules": "oops"}, id="rules-is-a-string"),
        pytest.param("not-an-object", id="ruleset-is-a-string"),
        pytest.param({"version": "R", "default": {"decision": "APPROVE", "reason": "NONE"}, "rules": [{"id": "X", "priority": 1, "enabled": True, "text": "If the amount is then decline it."}]}, id="unreadable-text"),
    ],
)
def test_a_malformed_ruleset_is_a_compilation_failure(
    client: TestClient, ruleset: object
) -> None:
    """The service must answer 422, not fall over.

    Before the fix these shapes raised an AttributeError inside the
    orchestrator and escaped as a 400 with the wrong code.
    """
    event = session_start(session_id="S-BAD-RULES")
    event["config"]["rules"] = ruleset
    response = client.post("/decide", json=event)

    assert response.status_code == 422, (response.status_code, response.json())
    assert response.json() == {"error": "COMPILATION_FAILED"}


def test_compile_ruleset_raises_compilation_error_for_a_bad_shape() -> None:
    with pytest.raises(CompilationError):
        compile_ruleset({"version": "R", "default": {"decision": "A", "reason": "NONE"}, "rules": [1]})
