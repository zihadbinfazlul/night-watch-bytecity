"""Banking mechanics: the money pipeline, the ledger, holds and freezes.

Problem Statement 10.1 - 10.5 is the source of truth for everything here:

  * 10.1  money in / money out, the available balance;
  * 10.2  the seven steps of the decision pipeline;
  * 10.3  hold capacity per hour;
  * 10.4  analyst verdicts;
  * 10.5  freezes.

These tests drive the real service over HTTP and check the money, not just
the shape of the answer.
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from audit_helpers import CUSTOMER

CUSTOMER_BLOCK = dict(CUSTOMER)

RULES_NONE = {
    "version": "R-1",
    "default": {"decision": "APPROVE", "reason": "NONE"},
    "rules": [],
}

RULES_ALWAYS_HOLD = {
    "version": "R-HOLD",
    "default": {"decision": "APPROVE", "reason": "NONE"},
    "rules": [
        {
            "id": "R-HOLD-01",
            "priority": 1,
            "enabled": True,
            "text": (
                "If the amount is 1 Taka or more, then hold it for the analysts "
                "as mule activity, and keep checking the rest."
            ),
        }
    ],
}

RULES_FREEZE = {
    "version": "R-FREEZE",
    "default": {"decision": "APPROVE", "reason": "NONE"},
    "rules": [
        {
            "id": "R-FREEZE-01",
            "priority": 1,
            "enabled": True,
            "text": (
                "If the amount is 1000 Taka or more, then decline it as card "
                "testing, freeze the account, and don't check any further rules."
            ),
        }
    ],
}


ACCOUNTS = [
    {"account_id": "A-113", "customer_id": "C-113", "balance": 100000},
    {"account_id": "A-114", "customer_id": "C-114", "balance": 100000},
]


def start(client: TestClient, rules=None, accounts=None, session_id="S-BANK",
          hold_capacity_per_hour=5) -> None:
    event = {
        "session_id": session_id,
        "seq": 1,
        "type": "SESSION_START",
        "ts": "2026-12-10T22:30:00+06:00",
        "received_at": "2026-12-10T22:30:00+06:00",
        "config": {
            "night_start": "2026-12-10T22:30:00+06:00",
            "night_end": "2026-12-11T04:00:00+06:00",
            "hold_capacity_per_hour": hold_capacity_per_hour,
            "gap_timeout_ms": 1500,
            "accounts": accounts if accounts is not None else [dict(a) for a in ACCOUNTS],
            "rules": rules if rules is not None else RULES_NONE,
        },
    }
    response = client.post("/decide", json=event)
    assert response.status_code == 200, response.json()


def transfer(seq, amount=10000, ts="2026-12-10T23:20:00+06:00", rail="NPSB",
             account_id="A-113", payee="X-771", memo="test", session_id="S-BANK"):
    return {
        "session_id": session_id,
        "seq": seq,
        "type": "TRANSFER",
        "ts": ts,
        "received_at": ts,
        "customer": dict(CUSTOMER_BLOCK),
        "account_id": account_id,
        "rail": rail,
        "device_id": "D-ff02",
        "geo": "Dhaka",
        "counterparty": {
            "account_id": payee,
            "bank": "Eastern Bank",
            "name": "Rakib Traders",
            "first_seen": None,
        },
        "amount": amount,
        "memo": memo,
    }


def card_txn(seq, amount=500, ts="2026-12-10T23:20:00+06:00", account_id="A-113",
             session_id="S-BANK"):
    return {
        "session_id": session_id,
        "seq": seq,
        "type": "CARD_TXN",
        "ts": ts,
        "received_at": ts,
        "customer": dict(CUSTOMER_BLOCK),
        "account_id": account_id,
        "card_id": "CRD-1",
        "merchant": {"id": "M-1", "category": "GROCERY", "country": "BD"},
        "entry_mode": "ONLINE",
        "amount": amount,
    }


def salary_credit(seq, amount=50000, ts="2026-12-10T23:20:00+06:00",
                  account_id="A-113", session_id="S-BANK"):
    return {
        "session_id": session_id,
        "seq": seq,
        "type": "SALARY_CREDIT",
        "ts": ts,
        "received_at": ts,
        "customer": dict(CUSTOMER_BLOCK),
        "account_id": account_id,
        "amount": amount,
        "source": "ACME LTD",
    }


def remittance_in(seq, amount=25000, ts="2026-12-10T23:20:00+06:00",
                  account_id="A-113", session_id="S-BANK"):
    return {
        "session_id": session_id,
        "seq": seq,
        "type": "REMITTANCE_IN",
        "ts": ts,
        "received_at": ts,
        "customer": dict(CUSTOMER_BLOCK),
        "account_id": account_id,
        "amount": amount,
        "source_country": "UK",
    }


# ---------------------------------------------------------------------------
# 10.1 Money in
# ---------------------------------------------------------------------------


def test_money_in_is_credited_and_never_reaches_the_rules(client: TestClient) -> None:
    """Step 1: "Credit the amount; respond APPROVE with ["NONE"]. No rules."""
    start(client, rules=RULES_ALWAYS_HOLD)

    response = client.post("/decide", json=salary_credit(2))
    body = response.json()
    assert response.status_code == 200, body
    assert body["decision"] == "APPROVE", body
    assert body["reason_codes"] == ["NONE"], body
    assert body["matched_rules"] == [], body
    assert body["balance_after"] == 100000 + 50000, body


def test_a_remittance_in_is_credited(client: TestClient) -> None:
    start(client)

    response = client.post("/decide", json=remittance_in(2))
    body = response.json()
    assert body["decision"] == "APPROVE", body
    assert body["reason_codes"] == ["NONE"], body
    assert body["balance_after"] == 125000, body


def test_money_in_is_credited_even_into_a_frozen_account(client: TestClient) -> None:
    """10.1: "Money coming in is always credited, even into a frozen account."""
    start(client, rules=RULES_FREEZE)

    response = client.post("/decide", json=transfer(2, amount=5000))
    body = response.json()
    assert body["decision"] == "DECLINE", body
    assert body["actions"] == [{"type": "FREEZE", "account_id": "A-113"}], body

    response = client.post("/decide", json=salary_credit(3, amount=1000))
    body = response.json()
    assert body["decision"] == "APPROVE", body
    assert body["balance_after"] == 101000, body


# ---------------------------------------------------------------------------
# 10.2 The pipeline steps
# ---------------------------------------------------------------------------


def test_an_approved_debit_lowers_the_available_balance(client: TestClient) -> None:
    start(client)

    response = client.post("/decide", json=card_txn(2, amount=500))
    body = response.json()
    assert body["decision"] == "APPROVE", body
    assert body["balance_after"] == 99500, body


def test_a_declined_event_changes_nothing(client: TestClient) -> None:
    """10.1: "DECLINE changes nothing." """
    start(client, rules=RULES_FREEZE)

    response = client.post("/decide", json=transfer(2, amount=5000))
    body = response.json()
    assert body["decision"] == "DECLINE", body
    assert body["balance_after"] == 100000, body


def test_insufficient_funds_declines_before_the_rules(client: TestClient) -> None:
    """Step 3 comes before step 4: the rules are never consulted."""
    start(client, rules=RULES_ALWAYS_HOLD)

    response = client.post("/decide", json=transfer(2, amount=200000))
    body = response.json()
    assert body["decision"] == "DECLINE", body
    assert body["reason_codes"] == ["INSUFFICIENT_FUNDS"], body
    # "Responses from steps 2 and 3 have matched_rules: [] and actions: []"
    assert body["matched_rules"] == [], body
    assert body["actions"] == [], body
    assert body["balance_after"] == 100000, body


def test_a_frozen_account_declines_before_the_rules(client: TestClient) -> None:
    """Step 2 comes before step 3 and before step 4."""
    start(client, rules=RULES_FREEZE)

    client.post("/decide", json=transfer(2, amount=5000))

    # Now the account is frozen; a later transfer must decline with
    # ACCOUNT_FROZEN even though it also has too little money.
    response = client.post("/decide", json=transfer(3, amount=999999))
    body = response.json()
    assert body["decision"] == "DECLINE", body
    assert body["reason_codes"] == ["ACCOUNT_FROZEN"], body
    assert body["matched_rules"] == [], body


def test_a_hold_reserves_the_money(client: TestClient) -> None:
    """10.1: "HOLD reserves it, which lowers the available balance"."""
    start(client, rules=RULES_ALWAYS_HOLD)

    response = client.post("/decide", json=transfer(2, amount=10000))
    body = response.json()
    assert body["decision"] == "HOLD", body
    assert body["reason_codes"] == ["MULE_ACTIVITY"], body
    assert body["balance_after"] == 90000, body


def test_hold_capacity_is_used_up_in_the_hour(client: TestClient) -> None:
    """10.3 and step 5: the second HOLD in the hour becomes APPROVE."""
    start(client, rules=RULES_ALWAYS_HOLD, hold_capacity_per_hour=1)

    response = client.post("/decide", json=transfer(2, amount=10000))
    body = response.json()
    assert body["decision"] == "HOLD", body
    assert body["reason_codes"] == ["MULE_ACTIVITY"], body

    response = client.post("/decide", json=transfer(3, amount=10000))
    body = response.json()
    assert body["decision"] == "APPROVE", body
    # "the decision becomes APPROVE and reason_codes becomes
    # ["HOLD_CAPACITY_EXCEEDED"].  matched_rules does not change."
    assert body["reason_codes"] == ["HOLD_CAPACITY_EXCEEDED"], body
    assert body["matched_rules"] == ["R-HOLD-01"], body


def test_hold_capacity_comes_back_in_the_next_hour(client: TestClient) -> None:
    """10.3: capacity is per hour, so a new hour has fresh capacity."""
    start(client, rules=RULES_ALWAYS_HOLD, hold_capacity_per_hour=1)

    response = client.post("/decide", json=transfer(2, amount=1000, ts="2026-12-10T23:20:00+06:00"))
    assert response.json()["decision"] == "HOLD", response.json()

    response = client.post("/decide", json=transfer(3, amount=1000, ts="2026-12-10T23:30:00+06:00"))
    assert response.json()["reason_codes"] == ["HOLD_CAPACITY_EXCEEDED"], response.json()

    # 00:10 the next day is a different Dhaka hour.
    response = client.post("/decide", json=transfer(4, amount=1000, ts="2026-12-11T00:10:00+06:00"))
    body = response.json()
    assert body["decision"] == "HOLD", body
    assert body["reason_codes"] == ["MULE_ACTIVITY"], body


# ---------------------------------------------------------------------------
# 10.1 An INTERNAL transfer credits the receiving account
# ---------------------------------------------------------------------------


def test_an_approved_internal_transfer_credits_the_receiver(client: TestClient) -> None:
    """10.1: "An approved INTERNAL transfer credits the receiving A- account
    immediately."""
    start(client)

    response = client.post(
        "/decide",
        json=transfer(2, amount=20000, rail="INTERNAL", account_id="A-113", payee="A-114"),
    )
    body = response.json()
    assert body["decision"] == "APPROVE", body
    assert body["balance_after"] == 80000, body

    import app.main as main_module

    session = main_module.store.get("S-BANK")
    assert session.balance_of("A-113") == 80000
    assert session.balance_of("A-114") == 120000


# ---------------------------------------------------------------------------
# 10.4 Analyst verdicts
# ---------------------------------------------------------------------------


def test_a_fraud_verdict_releases_the_reserved_money(client: TestClient) -> None:
    """10.4: "FRAUD returns the reserved amount to the sender (released)." """
    start(client, rules=RULES_ALWAYS_HOLD)

    response = client.post("/decide", json=transfer(2, amount=10000))
    assert response.json()["balance_after"] == 90000, response.json()

    verdict = {
        "session_id": "S-BANK",
        "seq": 3,
        "type": "ANALYST_VERDICT",
        "ts": "2026-12-10T23:30:00+06:00",
        "received_at": "2026-12-10T23:30:00+06:00",
        "ref_seq": 2,
        "verdict": "FRAUD",
    }
    response = client.post("/decide", json=verdict)
    assert response.status_code == 200, response.json()

    import app.main as main_module

    session = main_module.store.get("S-BANK")
    assert session.balance_of("A-113") == 100000, session.balance_of("A-113")


def test_a_legit_verdict_captures_the_reserved_money(client: TestClient) -> None:
    """10.4: "LEGIT turns the reservation into a final debit (captured)." """
    start(client, rules=RULES_ALWAYS_HOLD)

    client.post("/decide", json=transfer(2, amount=10000))

    verdict = {
        "session_id": "S-BANK",
        "seq": 3,
        "type": "ANALYST_VERDICT",
        "ts": "2026-12-10T23:30:00+06:00",
        "received_at": "2026-12-10T23:30:00+06:00",
        "ref_seq": 2,
        "verdict": "LEGIT",
    }
    client.post("/decide", json=verdict)

    import app.main as main_module

    session = main_module.store.get("S-BANK")
    assert session.balance_of("A-113") == 90000, session.balance_of("A-113")


def test_a_legit_verdict_on_an_internal_hold_credits_the_receiver(
    client: TestClient,
) -> None:
    """10.4: "on an INTERNAL transfer credits the receiving account"."""
    start(client, rules=RULES_ALWAYS_HOLD)

    client.post(
        "/decide",
        json=transfer(2, amount=20000, rail="INTERNAL", account_id="A-113", payee="A-114"),
    )

    verdict = {
        "session_id": "S-BANK",
        "seq": 3,
        "type": "ANALYST_VERDICT",
        "ts": "2026-12-10T23:30:00+06:00",
        "received_at": "2026-12-10T23:30:00+06:00",
        "ref_seq": 2,
        "verdict": "LEGIT",
    }
    client.post("/decide", json=verdict)

    import app.main as main_module

    session = main_module.store.get("S-BANK")
    assert session.balance_of("A-113") == 80000, session.balance_of("A-113")
    assert session.balance_of("A-114") == 120000, session.balance_of("A-114")


def test_a_verdict_on_a_non_hold_has_no_money_effect(client: TestClient) -> None:
    """10.4: "In every other case the verdict has no money effect"."""
    start(client)

    response = client.post("/decide", json=card_txn(2, amount=500))
    assert response.json()["balance_after"] == 99500, response.json()

    verdict = {
        "session_id": "S-BANK",
        "seq": 3,
        "type": "ANALYST_VERDICT",
        "ts": "2026-12-10T23:30:00+06:00",
        "received_at": "2026-12-10T23:30:00+06:00",
        "ref_seq": 2,
        "verdict": "FRAUD",
    }
    response = client.post("/decide", json=verdict)
    assert response.status_code == 200, response.json()

    import app.main as main_module

    session = main_module.store.get("S-BANK")
    assert session.balance_of("A-113") == 99500, session.balance_of("A-113")


def test_a_repeated_verdict_changes_nothing_more(client: TestClient) -> None:
    """10.4: "A repeated verdict changes nothing more." """
    start(client, rules=RULES_ALWAYS_HOLD)

    client.post("/decide", json=transfer(2, amount=10000))

    verdict = {
        "session_id": "S-BANK",
        "seq": 3,
        "type": "ANALYST_VERDICT",
        "ts": "2026-12-10T23:30:00+06:00",
        "received_at": "2026-12-10T23:30:00+06:00",
        "ref_seq": 2,
        "verdict": "FRAUD",
    }
    client.post("/decide", json=verdict)
    client.post("/decide", json={**verdict, "seq": 4, "ts": "2026-12-10T23:40:00+06:00",
                                  "received_at": "2026-12-10T23:40:00+06:00"})

    import app.main as main_module

    session = main_module.store.get("S-BANK")
    assert session.balance_of("A-113") == 100000, session.balance_of("A-113")


# ---------------------------------------------------------------------------
# 10.5 Freezes
# ---------------------------------------------------------------------------


def test_a_freeze_stops_later_money_out_events(client: TestClient) -> None:
    """10.5: "Every later money-out event from a frozen account is declined." """
    start(client, rules=RULES_FREEZE)

    response = client.post("/decide", json=transfer(2, amount=5000))
    body = response.json()
    assert body["decision"] == "DECLINE", body
    assert body["actions"] == [{"type": "FREEZE", "account_id": "A-113"}], body

    response = client.post("/decide", json=transfer(3, amount=5000))
    body = response.json()
    assert body["decision"] == "DECLINE", body
    assert body["reason_codes"] == ["ACCOUNT_FROZEN"], body
    assert body["actions"] == [], body
    assert body["balance_after"] == 100000, body


def test_a_freeze_cannot_be_undone(client: TestClient) -> None:
    """10.5: "A freeze lasts for the rest of the night and cannot be undone." """
    start(client, rules=RULES_FREEZE)

    client.post("/decide", json=transfer(2, amount=5000))

    # Even a later credit does not unfreeze the account.
    client.post("/decide", json=salary_credit(3, amount=1000))

    response = client.post("/decide", json=transfer(4, amount=100))
    body = response.json()
    assert body["reason_codes"] == ["ACCOUNT_FROZEN"], body


def test_the_freeze_only_applies_to_the_frozen_account(client: TestClient) -> None:
    """10.5: the freeze is on one account, not the whole customer.

    The rule freezes whichever account it matched, so A-114 is frozen by
    its own decline; what matters is that A-113's freeze did not reach
    A-114's earlier balance.
    """
    start(client, rules=RULES_FREEZE)

    client.post("/decide", json=transfer(2, amount=5000, account_id="A-113"))

    response = client.post(
        "/decide", json=transfer(3, amount=5000, account_id="A-114")
    )
    body = response.json()
    assert body["decision"] == "DECLINE", body
    assert body["reason_codes"] == ["CARD_TESTING"], body
    # The rule matched and said freeze, so this account is frozen too.
    assert body["actions"] == [{"type": "FREEZE", "account_id": "A-114"}], body
    # A-114's balance was not touched by A-113's earlier decline.
    assert body["balance_after"] == 100000, body

    import app.main as main_module

    session = main_module.store.get("S-BANK")
    assert session.balance_of("A-113") == 100000, session.balance_of("A-113")
    assert session.balance_of("A-114") == 100000, session.balance_of("A-114")


# ---------------------------------------------------------------------------
# The ledger stays exact under repeated events
# ---------------------------------------------------------------------------


def test_the_ledger_adds_up_over_a_long_night(client: TestClient) -> None:
    """Ten debits of 1000 must leave exactly 100000 - 10000."""
    start(client)

    for seq in range(2, 12):
        response = client.post("/decide", json=card_txn(seq, amount=1000))
        assert response.status_code == 200, response.json()

    response = client.post("/decide", json=card_txn(12, amount=1000))
    assert response.json()["balance_after"] == 89000, response.json()


def test_a_duplicate_money_event_does_not_move_the_money_twice(
    client: TestClient,
) -> None:
    """A duplicate must repeat the first answer, not apply the money again."""
    start(client)

    event = card_txn(2, amount=5000)
    first = client.post("/decide", json=event).json()
    second = client.post("/decide", json=event).json()
    third = client.post("/decide", json=event).json()

    assert first == second == third, (first, second, third)
    assert first["balance_after"] == 95000, first
