"""Complete end-to-end replay of the official Night 0 practice night.

The dataset is `Night_Watch_Night_0.json`, published with the problem
statement.  It is read-only here: this module never writes to it and never
hardcodes an expected answer into application logic.  Every expected value
comes from the file itself.

Delivery order
--------------
The statement says the file "lists every delivery in the order the grader
sends it, with its wave".  The `waves` entry describes the one out-of-order
wave: `{"kind": "ooo", "order": [4, 3]}` with `block: 0` on both deliveries.
So seq 4 is sent first inside that block and seq 3 second, which makes the
true arrival order 1, 2, 4, 3, 5, 6, 7.

Comparison
----------
Every graded field of every response is compared separately, so a failure
names the exact field that broke rather than just "the body differs".
"""

from __future__ import annotations

import json
import os
import sys
import threading
import time
from typing import Any

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from fastapi.testclient import TestClient

from app.main import app

NIGHT0_PATH = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    "docs",
    "extracted",
    "problem_set",
    "Night_Watch_Night_0.json",
)

# The fields the grader grades, per Problem Statement 11.
GRADED_FIELDS = (
    "decision",
    "reason_codes",
    "matched_rules",
    "actions",
    "balance_after",
    "facts",
)

# `explanation` is required on money events but "is not scored"
# (Problem Statement 8.2).  We check that it is present and non-empty, but we
# do not compare its wording.


# ---------------------------------------------------------------------------
# Dataset reading
# ---------------------------------------------------------------------------


def load_night0() -> dict[str, Any]:
    with open(NIGHT0_PATH, encoding="utf-8") as handle:
        return json.load(handle)


def arrival_order(night: dict[str, Any]) -> list[dict[str, Any]]:
    """The deliveries in the order the grader sends them.

    Deliveries inside one out-of-order block are re-ordered by the wave's
    `order` list; every other delivery keeps its file order.
    """
    deliveries = night["deliveries"]

    # The wave's `order` list gives the position of each seq inside its
    # block: "order": [4, 3] means seq 4 is sent first, seq 3 second.
    seq_to_position: dict[int, int] = {}
    for wave in night.get("waves", []):
        if wave.get("kind") != "ooo":
            continue
        for position, seq in enumerate(wave.get("order", [])):
            seq_to_position[seq] = position

    result: list[tuple[Any, dict[str, Any]]] = []
    for delivery in deliveries:
        if delivery.get("wave") == "ooo" and "block" in delivery:
            seq = delivery["event"]["seq"]
            result.append((seq_to_position.get(seq, 0), delivery))
        else:
            result.append((None, delivery))

    # Only the members of a block are re-ordered; everything else keeps its
    # place in the night.
    ordered: list[dict[str, Any]] = []
    index = 0
    while index < len(result):
        marker, delivery = result[index]
        if marker is None:
            ordered.append(delivery)
            index += 1
            continue
        block_members = []
        scan = index
        while scan < len(result) and result[scan][0] is not None:
            block_members.append(result[scan])
            scan += 1
        block_members.sort(key=lambda item: item[0])
        ordered.extend(item[1] for item in block_members)
        index = scan
    return ordered


# ---------------------------------------------------------------------------
# Field-by-field comparison
# ---------------------------------------------------------------------------


def compare_fields(expected: dict[str, Any], actual: dict[str, Any]) -> list[str]:
    """Return a list of human-readable field differences (empty when equal)."""
    problems: list[str] = []

    for field in GRADED_FIELDS:
        if field not in expected:
            continue
        exp = expected[field]
        act = actual.get(field)
        if exp != act:
            problems.append(f"{field}: expected {exp!r}, got {act!r}")

    # Any extra graded field we produced that the grader did not expect.
    for field in GRADED_FIELDS:
        if field not in expected and field in actual and actual[field] not in (None, [], {}):
            problems.append(f"{field}: unexpected extra value {actual[field]!r}")

    return problems


# ---------------------------------------------------------------------------
# The replay itself
# ---------------------------------------------------------------------------


@pytest.fixture()
def client() -> TestClient:
    # A fresh app per test keeps the nights isolated.
    from app.main import app as fresh_app
    import app.main as main_module

    # Reset the shared store so each test starts from a clean slate.
    main_module.store = type(main_module.store)()
    main_module.orchestrator = type(main_module.orchestrator)(main_module.store)
    fresh_app.dependency_overrides = {}
    return TestClient(fresh_app)


@pytest.fixture()
def night() -> dict[str, Any]:
    return load_night0()


def replay(client: TestClient, night: dict[str, Any]) -> list[dict[str, Any]]:
    """Send every delivery to the service and collect the outcomes.

    The grader sends an out-of-order wave concurrently: the wave's first
    event goes out, and the next one follows a short stagger later while the
    first request is still open.  We reproduce that with one thread per
    delivery inside a wave, so a wave event that arrives late can still be
    admitted while an earlier one waits for it.
    """
    results: list[dict[str, Any]] = []
    for wave_deliveries in group_into_waves(night):
        results.extend(replay_wave(client, wave_deliveries))
    return results


def group_into_waves(night: dict[str, Any]) -> list[list[dict[str, Any]]]:
    """Split the arrival order into the waves that are sent concurrently.

    A `seq` wave is one request at a time.  An `ooo` wave is a block of
    requests sent together, staggered by at most 100 ms.
    """
    waves: list[list[dict[str, Any]]] = []
    current: list[dict[str, Any]] = []
    current_kind: str | None = None

    for delivery in arrival_order(night):
        kind = delivery.get("wave", "seq")
        if kind != current_kind:
            if current:
                waves.append(current)
            current = []
            current_kind = kind
        current.append(delivery)
    if current:
        waves.append(current)
    return waves


# The grader staggers the events inside one out-of-order wave by at most
# 100 ms (Problem Statement 6.2).
WAVE_STAGGER_SECONDS = 0.05


def replay_wave(
    client: TestClient, wave_deliveries: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """Send one wave and return the outcomes in the wave's arrival order."""
    if len(wave_deliveries) == 1:
        delivery = wave_deliveries[0]
        response = client.post("/decide", json=delivery["event"])
        return [
            {
                "delivery": delivery,
                "event": delivery["event"],
                "status": response.status_code,
                "body": _json(response),
            }
        ]

    # An out-of-order wave: send each event on its own thread, staggered.
    outcomes: list[dict[str, Any] | None] = [None] * len(wave_deliveries)

    def send(index: int, delivery: dict[str, Any]) -> None:
        time.sleep(index * WAVE_STAGGER_SECONDS)
        response = client.post("/decide", json=delivery["event"])
        outcomes[index] = {
            "delivery": delivery,
            "event": delivery["event"],
            "status": response.status_code,
            "body": _json(response),
        }

    threads = [
        threading.Thread(target=send, args=(index, delivery))
        for index, delivery in enumerate(wave_deliveries)
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=30)
    return [outcome for outcome in outcomes if outcome is not None]


def _json(response: Any) -> dict[str, Any]:
    try:
        body = response.json()
    except Exception:
        return {"__not_json__": response.text}
    return body if isinstance(body, dict) else {"__not_an_object__": body}


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------


def test_dataset_shape(night: dict[str, Any]) -> None:
    """The official file is what we think it is."""
    assert night["night"] == "P-03"
    assert night["path"] == "main"
    assert len(night["deliveries"]) == 7
    waves = night["waves"]
    assert len(waves) == 1
    assert waves[0]["kind"] == "ooo"
    assert waves[0]["order"] == [4, 3]


def test_arrival_order_is_out_of_order(night: dict[str, Any]) -> None:
    """The arrival order really does deliver seq 4 before seq 3."""
    order = [d["event"]["seq"] for d in arrival_order(night)]
    assert order == [1, 2, 4, 3, 5, 6, 7]


def test_every_delivery_matches_expected(client: TestClient, night: dict[str, Any]) -> None:
    """Replay the whole night and compare every graded field of every delivery.

    The parameterisation is built from the dataset itself, so a delivery can
    never be silently skipped.
    """
    results = replay(client, night)

    assert len(results) == len(night["deliveries"]), (
        "not every delivery was replayed"
    )

    failures: list[str] = []
    for result in results:
        event = result["event"]
        delivery = result["delivery"]
        seq = event["seq"]

        expected_status = delivery["status"]
        expected_body = delivery["body"]
        actual_status = result["status"]
        actual_body = result["body"]

        if actual_status != expected_status:
            failures.append(
                f"seq {seq} ({event['type']}): status expected "
                f"{expected_status}, got {actual_status} (body={actual_body!r})"
            )
            continue

        problems = compare_fields(expected_body, actual_body)
        if problems:
            failures.append(
                f"seq {seq} ({event['type']}): " + "; ".join(problems)
            )

    assert not failures, "\n".join(failures)


def test_status_and_decision_per_delivery(
    client: TestClient, night: dict[str, Any]
) -> None:
    """Per-delivery status and decision, reported individually."""
    results = replay(client, night)
    seen: list[tuple[int, str, int, str, str]] = []
    for result in results:
        expected = result["delivery"]
        seen.append(
            (
                result["event"]["seq"],
                result["event"]["type"],
                expected["status"],
                result["status"],
                result["body"].get("decision", "<none>"),
            )
        )
    assert all(exp_status == act_status for _, _, exp_status, act_status, _ in seen), seen
    assert all(
        expected["body"]["decision"] == result["body"]["decision"]
        for expected, result in zip(
            [d for d in night["deliveries"]], results
        )
    ), seen


def test_money_event_fields(client: TestClient, night: dict[str, Any]) -> None:
    """The TRANSFER at seq 6 carries the whole graded payload."""
    results = replay(client, night)
    transfer = next(r for r in results if r["event"]["seq"] == 6)
    expected = transfer["delivery"]["body"]
    body = transfer["body"]

    assert body["decision"] == "HOLD"
    assert body["reason_codes"] == ["ACCOUNT_TAKEOVER"]
    assert body["matched_rules"] == ["R-ATO-03"]
    assert body["actions"] == []
    assert body["balance_after"] == 65000
    assert body["facts"] == {
        "f.mins_since_sim_swap": 15,
        "counterparty.is_new": True,
        "f.out_count_10m": 0,
        "f.failed_logins_45m": 2,
    }
    assert isinstance(body["explanation"], str) and body["explanation"]
    assert compare_fields(expected, body) == []


def test_facts_carry_only_what_the_rules_read(
    client: TestClient, night: dict[str, Any]
) -> None:
    """Facts must not echo event fields or features no rule reads."""
    results = replay(client, night)
    transfer = next(r for r in results if r["event"]["seq"] == 6)
    facts = transfer["body"]["facts"]

    # The R-2 rules read exactly these four keywords.
    assert set(facts) == {
        "f.mins_since_sim_swap",
        "counterparty.is_new",
        "f.out_count_10m",
        "f.failed_logins_45m",
    }
    # No event.* echo, even though the event carries amount, rail and so on.
    assert not any(key.startswith("event.") for key in facts)


def test_historical_features_are_computed(
    client: TestClient, night: dict[str, Any]
) -> None:
    """The facts depend on what happened earlier in the night.

    f.mins_since_sim_swap = 15  -> the SIM swap at 23:05, event at 23:20.
    f.failed_logins_45m    = 2   -> the two failed logins at 22:40 and 23:03.
    f.out_count_10m        = 0   -> no outgoing payment before 23:20.
    """
    results = replay(client, night)
    transfer = next(r for r in results if r["event"]["seq"] == 6)
    facts = transfer["body"]["facts"]

    assert facts["f.mins_since_sim_swap"] == 15
    assert facts["f.failed_logins_45m"] == 2
    assert facts["f.out_count_10m"] == 0
    assert facts["counterparty.is_new"] is True


def test_balance_after_reflects_the_hold(
    client: TestClient, night: dict[str, Any]
) -> None:
    """A HOLD reserves the amount: 80000 - 15000 = 65000."""
    results = replay(client, night)
    transfer = next(r for r in results if r["event"]["seq"] == 6)
    assert transfer["body"]["balance_after"] == 65000


def test_ruleset_activation_timing(
    client: TestClient, night: dict[str, Any]
) -> None:
    """R-1 is live until the RULES_UPDATE at seq 5; R-2 after it."""
    from app.main import store

    replay(client, night)

    session = store.get("S-014")
    assert session is not None
    assert session.ruleset_version == "R-2"
    assert [rule.id for rule in session.ruleset.rules] == ["R-ATO-02", "R-ATO-03"]


def test_no_freeze_was_applied(client: TestClient, night: dict[str, Any]) -> None:
    """No rule matched with DECLINE, so nothing was frozen."""
    from app.main import store

    replay(client, night)

    session = store.get("S-014")
    assert session is not None
    account = session.account("A-113")
    assert account is not None
    assert account.frozen is False


def test_hold_is_recorded_and_open(client: TestClient, night: dict[str, Any]) -> None:
    """The HOLD at seq 6 reserves 15000 and is still open."""
    from app.main import store

    replay(client, night)

    session = store.get("S-014")
    assert session is not None
    hold = session.holds.get(6)
    assert hold is not None
    assert hold.amount == 15000
    assert hold.resolved is False
    assert hold.account_id == "A-113"


def test_session_state_is_isolated_and_complete(
    client: TestClient, night: dict[str, Any]
) -> None:
    """Every valid event of the night is in the history, in seq order."""
    from app.main import store

    replay(client, night)

    session = store.get("S-014")
    assert session is not None
    assert session.account("A-113") is not None
    assert session.balance_of("A-113") == 65000

    history_seqs = [event.seq for event in session.history.events]
    assert history_seqs == sorted(history_seqs)
    assert set(history_seqs) == {1, 2, 3, 4, 5, 6, 7}


def test_duplicate_delivery_repeats_the_first_response(
    client: TestClient, night: dict[str, Any]
) -> None:
    """A duplicate seq must answer exactly as the first time.

    The problem statement: "Answer a duplicate with exactly the response you
    gave that seq the first time, even if the rules have changed since."
    """
    results = replay(client, night)
    transfer = next(r for r in results if r["event"]["seq"] == 6)

    # Send seq 6 again, unchanged.
    duplicate = client.post("/decide", json=transfer["event"])
    assert duplicate.status_code == 200
    assert duplicate.json() == transfer["body"]

    # And the balance must not move a second time.
    from app.main import store

    session = store.get("S-014")
    assert session is not None
    assert session.balance_of("A-113") == 65000


def test_duplicate_after_a_rules_change_still_repeats(
    client: TestClient, night: dict[str, Any]
) -> None:
    """The stored answer survives a later ruleset.

    We replay the night, then send a *new* ruleset and then the duplicate of
    seq 6.  The duplicate must still return the original HOLD.
    """
    results = replay(client, night)
    transfer = next(r for r in results if r["event"]["seq"] == 6)

    # A ruleset that would DECLINE the transfer, so a re-evaluation would
    # clearly differ from the stored answer.  The wording is the official
    # R-ATO-02 text, which is known to compile.
    new_rules = {
        "version": "R-3",
        "default": {"decision": "APPROVE", "reason": "NONE"},
        "rules": [
            {
                "id": "R-ATO-02",
                "priority": 10,
                "enabled": True,
                "text": (
                    "If the customer's SIM was swapped 60 minutes ago or less, "
                    "and it's a transfer to a payee they have never paid before, "
                    "and on top of both of those either the amount is 50000 Taka "
                    "or more or the account has already sent 1 or more outgoing "
                    "payments (transfers, MFS cash-outs, card payments or bill "
                    "payments) in the 10 minutes before this one, then decline "
                    "it as an account takeover, freeze the account, and don't "
                    "check any further rules."
                ),
            }
        ],
    }
    update = {
        "session_id": "S-014",
        "seq": 8,
        "type": "RULES_UPDATE",
        "ts": "2026-12-10T23:40:00+06:00",
        "received_at": "2026-12-10T23:40:00+06:00",
        "rules": new_rules,
    }
    response = client.post("/decide", json=update)
    assert response.status_code == 200, response.json()

    duplicate = client.post("/decide", json=transfer["event"])
    assert duplicate.status_code == 200
    assert duplicate.json() == transfer["body"]
    assert duplicate.json()["decision"] == "HOLD"


def test_out_of_order_delivery_is_put_back_in_order(
    client: TestClient, night: dict[str, Any]
) -> None:
    """Seq 4 arrives before seq 3; both are answered and the night is ordered.

    The SIM swap at seq 4 must be in the history *before* the transfer at
    seq 6, so that f.mins_since_sim_swap is 15 and not "missing".
    """
    results = replay(client, night)

    by_seq = {r["event"]["seq"]: r for r in results}
    assert by_seq[4]["status"] == 200
    assert by_seq[3]["status"] == 200
    assert by_seq[3]["body"]["decision"] == "ACK"
    assert by_seq[4]["body"]["decision"] == "ACK"

    from app.main import store

    session = store.get("S-014")
    assert session is not None
    history_seqs = [event.seq for event in session.history.events]
    assert history_seqs == sorted(history_seqs)
    assert 3 in history_seqs and 4 in history_seqs


def test_non_money_events_answer_plain_ack(
    client: TestClient, night: dict[str, Any]
) -> None:
    """Every non-money event gets exactly the plain ACK."""
    results = replay(client, night)
    for result in results:
        if result["event"]["type"] in ("TRANSFER", "MFS_CASHOUT", "CARD_TXN",
                                       "BILL_PAY", "SALARY_CREDIT",
                                       "REMITTANCE_IN"):
            continue
        assert result["body"] == {
            "decision": "ACK",
            "reason_codes": ["NONE"],
            "matched_rules": [],
            "actions": [],
        }, result["event"]["seq"]


# ---------------------------------------------------------------------------
# Concurrency and isolation
# ---------------------------------------------------------------------------


def test_a_waiting_gap_does_not_block_other_requests(
    client: TestClient, night: dict[str, Any]
) -> None:
    """An event waiting for a missing earlier event must not stall the service.

    The out-of-order wave leaves the service waiting for the gap to fill.
    While it waits, another night has to be served straight away.
    """
    # Start the official night, then send seq 4, which has to wait for seq 3.
    first = night["deliveries"][0]
    assert client.post("/decide", json=first["event"]).status_code == 200

    seq4 = next(d for d in night["deliveries"] if d["event"]["seq"] == 4)

    waiting: dict[str, Any] = {}

    def send_waiting() -> None:
        waiting["response"] = client.post("/decide", json=seq4["event"])

    thread = threading.Thread(target=send_waiting)
    thread.start()
    time.sleep(0.05)

    # While the gap is open, a different night must be answered promptly.
    other = _simple_night("S-OTHER", "A-OTHER", "C-OTHER")
    started = time.monotonic()
    response = client.post("/decide", json=other["start"])
    elapsed = time.monotonic() - started

    thread.join(timeout=30)

    assert response.status_code == 200, response.json()
    # The gap timeout is 1500 ms; a blocked event loop would push this well
    # past it.
    assert elapsed < 1.0, f"the service stalled for {elapsed:.3f}s"


def test_nights_are_isolated(client: TestClient, night: dict[str, Any]) -> None:
    """Two nights running at once do not see each other's state."""
    other = _simple_night("S-OTHER", "A-OTHER", "C-OTHER")
    assert client.post("/decide", json=other["start"]).status_code == 200

    replay(client, night)

    from app.main import store

    official = store.get("S-014")
    assert official is not None
    assert official.balance_of("A-113") == 65000

    other_session = store.get("S-OTHER")
    assert other_session is not None
    # The other night never sent a transfer, so its balance is untouched.
    assert other_session.balance_of("A-OTHER") == 50000
    # Its history holds only its own SESSION_START.
    assert [event.seq for event in other_session.history.events] == [1]
    # And it has no responses from the official night.
    assert sorted(other_session.responses) == [1]


def _simple_night(session_id: str, account_id: str, customer_id: str) -> dict[str, Any]:
    """A minimal, valid night used for the isolation checks."""
    start = {
        "session_id": session_id,
        "seq": 1,
        "received_at": "2026-12-10T22:30:00+06:00",
        "ts": "2026-12-10T22:30:00+06:00",
        "type": "SESSION_START",
        "config": {
            "night_start": "2026-12-10T22:30:00+06:00",
            "night_end": "2026-12-11T04:00:00+06:00",
            "hold_capacity_per_hour": 5,
            "gap_timeout_ms": 1500,
            "accounts": [
                {"account_id": account_id, "customer_id": customer_id, "balance": 50000}
            ],
            "rules": {
                "version": "R-1",
                "default": {"decision": "APPROVE", "reason": "NONE"},
                "rules": [],
            },
        },
    }
    return {"start": start}
