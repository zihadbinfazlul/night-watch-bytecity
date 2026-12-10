"""STEP 4 -- TASK 2: concurrency.

Every scenario here drives a real uvicorn server over real HTTP, with
several threads in flight at the same time, and then checks the night that
comes out the other side.

The rules being tested come from the statement:

  * "Several of your nights run at the same time." (6)
  * "nights are fully isolated" (6)
  * "The events of a night may not reach you in the order they happened." (6)
  * "The same event may reach you more than once (same seq, same payload).
    Answer a duplicate with exactly the response you gave that seq the
    first time." (6)
  * "Stagger inside an out-of-order wave at most 100 ms" (6.2)
  * "Rush hour size up to about 30 requests" (6.2)
"""

from __future__ import annotations

import threading
import time

import httpx

from perf_helpers import (
    Latency,
    make_cashout,
    make_card_txn,
    make_login,
    make_rules_update,
    make_salary_credit,
    make_session_end,
    make_session_start,
    make_sim_swap,
    make_transfer,
    post_event,
    run_concurrent_batch,
    run_load,
)

ENFORCED_TIMEOUT_S = 8.0


# ---------------------------------------------------------------------------
# 1. Several independent nights at the same time
# ---------------------------------------------------------------------------


def test_independent_nights_run_at_the_same_time(clean_server) -> None:
    """Ten nights, all in flight together, each with its own events.

    "Several of your nights run at the same time" and "nights are fully
    isolated".  Every night must get its own correct answers.

    The statement says the grader "sends SESSION_START alone and waits for
    your ACK before sending anything else in that night" (6), so the start
    of each night goes first and the rest of the night follows.
    """
    night_count = 10
    events_per_night = 6

    # --- the SESSION_START of every night, all at once -----------------
    starts = [make_session_start(session_id=f"S-MULTI-{night}") for night in range(night_count)]
    start_result = run_load(clean_server.base_url, starts, concurrency=night_count)
    assert start_result.errors == [], start_result.errors
    assert start_result.failures == 0, start_result.summary()

    # --- the rest of every night, all at once --------------------------
    requests: list[dict] = []
    for night in range(night_count):
        session_id = f"S-MULTI-{night}"
        requests.append(
            make_login(2, session_id=session_id, ts="2026-12-10T22:40:00+06:00")
        )
        requests.append(
            make_login(3, session_id=session_id, ts="2026-12-10T22:45:00+06:00")
        )
        requests.append(
            make_sim_swap(4, session_id=session_id, ts="2026-12-10T23:05:00+06:00")
        )
        requests.append(
            make_transfer(5, session_id=session_id, ts="2026-12-10T23:20:00+06:00")
        )
        requests.append(make_session_end(6, session_id=session_id))

    result = run_load(clean_server.base_url, requests, concurrency=night_count)

    assert result.errors == [], result.errors
    assert result.failures == 0, result.summary()
    assert result.successes == len(requests), result.summary()
    assert result.latencies and max(result.latencies) < ENFORCED_TIMEOUT_S * 1000.0

    print(f"\nindependent nights: {result.summary()}")


# ---------------------------------------------------------------------------
# 2. Concurrent in-order events of the same night
# ---------------------------------------------------------------------------


def test_concurrent_in_order_events_of_one_night(clean_server) -> None:
    """The same night's events sent together, in their true order.

    The night must still process them in seq order, whatever order the
    sockets deliver them in.
    """
    session_id = "S-INORDER"
    with httpx.Client(base_url=clean_server.base_url, timeout=30.0) as client:
        status, body, _ = post_event(client, make_session_start(session_id=session_id))
        assert status == 200
        assert body["decision"] == "ACK"

        events = [
            make_login(2, session_id=session_id, ts="2026-12-10T22:40:00+06:00"),
            make_login(3, session_id=session_id, ts="2026-12-10T22:45:00+06:00"),
            make_sim_swap(4, session_id=session_id, ts="2026-12-10T23:05:00+06:00"),
            make_transfer(5, session_id=session_id, ts="2026-12-10T23:20:00+06:00"),
        ]

        # All four arrive at once.  Each one that is not yet its turn waits
        # for the gap to fill, so all four must be answered 200 ACK/decision.
        outcomes = run_concurrent_batch(
            clean_server.base_url, [[event] for event in events]
        )

    assert len(outcomes) == 4
    statuses = [status for status, _, _ in outcomes]
    assert all(200 <= status < 300 for status in statuses), statuses

    # The transfer is the one that carries money, so it is the one whose
    # balance and decision have to be right.
    transfer_body = outcomes[3][1]
    assert transfer_body["decision"] in {"APPROVE", "HOLD", "DECLINE"}
    assert "balance_after" in transfer_body


# ---------------------------------------------------------------------------
# 3. Concurrent out-of-order events (the documented wave)
# ---------------------------------------------------------------------------


def test_concurrent_out_of_order_wave(clean_server) -> None:
    """The Night 0 shape: seq 4 and seq 3 arrive together, 4 first.

    Both must be answered 200, and the night's history must end up in seq
    order, not arrival order.
    """
    session_id = "S-OOO"
    with httpx.Client(base_url=clean_server.base_url, timeout=30.0) as client:
        status, _, _ = post_event(client, make_session_start(session_id=session_id))
        assert status == 200
        status, _, _ = post_event(
            client, make_login(2, session_id=session_id, ts="2026-12-10T22:40:00+06:00")
        )
        assert status == 200

        # The wave: seq 4 is sent first, seq 3 second, within 100 ms.  Both
        # are in flight at the same time, which is what a wave is.
        outcomes = run_concurrent_batch(
            clean_server.base_url,
            [
                [make_sim_swap(4, session_id=session_id, ts="2026-12-10T23:05:00+06:00")],
                [make_login(3, session_id=session_id, ts="2026-12-10T23:03:00+06:00")],
            ],
        )

        status, _, _ = post_event(
            client, make_session_end(5, session_id=session_id)
        )
        assert status == 200

    assert len(outcomes) == 2
    statuses = [status for status, _, _ in outcomes]
    assert all(200 <= status < 300 for status in statuses), statuses

    # The night must now be in order: the next seq is 6.
    import app.main as main_module

    session = main_module.store.get(session_id)
    assert session is not None
    assert session.next_expected_seq == 6, session.next_expected_seq
    assert session.pending == {}, session.pending
    assert session.given_up == set(), session.given_up

    history_seqs = [event.seq for event in session.history.events]
    assert history_seqs == sorted(history_seqs), history_seqs
    assert set(history_seqs) >= {1, 2, 3, 4, 5}, history_seqs


def test_out_of_order_wave_under_repeated_load(clean_server) -> None:
    """The out-of-order wave, twenty nights at once.

    This is where a lock-ordering bug or a lost event would show up.
    """
    nights = 20
    batches = []
    for night in range(nights):
        session_id = f"S-OOO-LOAD-{night}"
        with httpx.Client(base_url=clean_server.base_url, timeout=30.0) as client:
            post_event(client, make_session_start(session_id=session_id))
            post_event(
                client,
                make_login(2, session_id=session_id, ts="2026-12-10T22:40:00+06:00"),
            )
        batches.append(
            [
                make_sim_swap(
                    4, session_id=session_id, ts="2026-12-10T23:05:00+06:00"
                ),
                make_login(
                    3, session_id=session_id, ts="2026-12-10T23:03:00+06:00"
                ),
            ]
        )

    outcomes = run_concurrent_batch(clean_server.base_url, batches)

    assert len(outcomes) == nights * 2
    statuses = [status for status, _, _ in outcomes]
    assert all(200 <= status < 300 for status in statuses), statuses

    import app.main as main_module

    for night in range(nights):
        session = main_module.store.get(f"S-OOO-LOAD-{night}")
        assert session is not None
        assert session.next_expected_seq == 5, (
            f"night {night}: {session.next_expected_seq}"
        )
        assert session.pending == {}, f"night {night}: {session.pending}"
        assert session.given_up == set(), f"night {night}: {session.given_up}"
        history_seqs = [event.seq for event in session.history.events]
        assert history_seqs == sorted(history_seqs), f"night {night}: {history_seqs}"


def test_out_of_order_wave_with_a_real_stagger(clean_server) -> None:
    """The grader's shape exactly: seq 4 first, seq 3 second, within 100 ms.

    Both requests are open at the same time; the second one leaves 50 ms
    after the first, which is inside the documented stagger.
    """
    session_id = "S-STAGGER"
    with httpx.Client(base_url=clean_server.base_url, timeout=30.0) as client:
        post_event(client, make_session_start(session_id=session_id))
        post_event(
            client, make_login(2, session_id=session_id, ts="2026-12-10T22:40:00+06:00")
        )

    started = time.perf_counter()
    outcomes = run_concurrent_batch(
        clean_server.base_url,
        [
            [make_sim_swap(4, session_id=session_id, ts="2026-12-10T23:05:00+06:00")],
            [make_login(3, session_id=session_id, ts="2026-12-10T23:03:00+06:00")],
        ],
        stagger_ms=50.0,
    )
    elapsed_s = time.perf_counter() - started

    statuses = [status for status, _, _ in outcomes]
    assert all(200 <= status < 300 for status in statuses), statuses
    # The gap must have filled well inside the 1500 ms gap timeout, so the
    # wave must not have cost the whole timeout.
    assert elapsed_s < 1.5, elapsed_s

    import app.main as main_module

    session = main_module.store.get(session_id)
    assert session is not None
    assert session.next_expected_seq == 5, session.next_expected_seq
    assert session.given_up == set(), session.given_up
    history_seqs = [event.seq for event in session.history.events]
    assert history_seqs == sorted(history_seqs), history_seqs
    assert set(history_seqs) >= {1, 2, 3, 4}, history_seqs


# ---------------------------------------------------------------------------
# 4. Concurrent duplicate events
# ---------------------------------------------------------------------------


def test_concurrent_duplicates_get_the_same_answer(clean_server) -> None:
    """The same event, sent eight times at once.

    "Answer a duplicate with exactly the response you gave that seq the
    first time, even if the rules have changed since."  So all eight
    responses must be identical, and the money must be applied once.
    """
    session_id = "S-DUP"
    with httpx.Client(base_url=clean_server.base_url, timeout=30.0) as client:
        post_event(client, make_session_start(session_id=session_id))
        post_event(
            client, make_login(2, session_id=session_id, ts="2026-12-10T22:40:00+06:00")
        )
        post_event(
            client, make_sim_swap(3, session_id=session_id, ts="2026-12-10T23:05:00+06:00")
        )

        transfer = make_transfer(
            4, session_id=session_id, ts="2026-12-10T23:20:00+06:00", amount=15000
        )

        outcomes = run_concurrent_batch(
            clean_server.base_url, [[transfer] for _ in range(8)]
        )

    statuses = [status for status, _, _ in outcomes]
    bodies = [body for _, body, _ in outcomes]

    assert all(200 <= status < 300 for status in statuses), statuses

    # Every duplicate must get exactly the same body.
    first = bodies[0]
    for index, body in enumerate(bodies[1:], start=1):
        assert body == first, f"duplicate {index} differs: {body} != {first}"

    # The ledger must have moved exactly once.
    import app.main as main_module

    session = main_module.store.get(session_id)
    assert session is not None
    balance = session.balance_of("A-113")
    start_balance = 8000000
    if first["decision"] == "APPROVE":
        assert balance == start_balance - 15000, balance
    elif first["decision"] == "HOLD":
        assert balance == start_balance - 15000, balance
    else:
        assert balance == start_balance, balance


def test_concurrent_duplicates_of_a_session_start(clean_server) -> None:
    """A SESSION_START sent many times at once creates one night."""
    session_id = "S-DUP-START"
    start = make_session_start(session_id=session_id)

    outcomes = run_concurrent_batch(
        clean_server.base_url, [[start] for _ in range(10)]
    )

    statuses = [status for status, _, _ in outcomes]
    bodies = [body for _, body, _ in outcomes]

    assert all(status == 200 for status in statuses), statuses
    assert all(body == bodies[0] for body in bodies), bodies

    import app.main as main_module

    session = main_module.store.get(session_id)
    assert session is not None
    # Only one start may have taken the seq's turn.
    assert session.next_expected_seq == 2, session.next_expected_seq
    assert len(session.responses) == 1, session.responses


# ---------------------------------------------------------------------------
# 5. Requests during a ruleset update
# ---------------------------------------------------------------------------


def test_requests_during_a_ruleset_update(clean_server) -> None:
    """Money events and a RULES_UPDATE in flight together.

    The update must not tear the ruleset in half, and no event may be lost.
    """
    session_id = "S-RULES-RACE"
    with httpx.Client(base_url=clean_server.base_url, timeout=30.0) as client:
        post_event(client, make_session_start(session_id=session_id))
        post_event(
            client, make_login(2, session_id=session_id, ts="2026-12-10T22:40:00+06:00")
        )
        post_event(
            client, make_login(3, session_id=session_id, ts="2026-12-10T22:45:00+06:00")
        )
        post_event(
            client, make_sim_swap(4, session_id=session_id, ts="2026-12-10T23:05:00+06:00")
        )

    # seq 5 is the ruleset update, seqs 6-9 are money events behind it.
    events = [
        make_rules_update(5, session_id=session_id, ts="2026-12-10T23:10:00+06:00"),
        make_transfer(6, session_id=session_id, ts="2026-12-10T23:20:00+06:00"),
        make_card_txn(7, session_id=session_id, ts="2026-12-10T23:21:00+06:00"),
        make_cashout(8, session_id=session_id, ts="2026-12-10T23:22:00+06:00"),
        make_salary_credit(9, session_id=session_id, ts="2026-12-10T23:23:00+06:00"),
    ]

    outcomes = run_concurrent_batch(
        clean_server.base_url, [[event] for event in events]
    )

    statuses = [status for status, _, _ in outcomes]
    assert all(200 <= status < 300 for status in statuses), statuses

    import app.main as main_module

    session = main_module.store.get(session_id)
    assert session is not None
    assert session.next_expected_seq == 10, session.next_expected_seq
    assert session.pending == {}, session.pending
    assert session.given_up == set(), session.given_up
    assert session.rules_compiled is True
    assert session.ruleset is not None


def test_a_failed_rules_update_during_load_keeps_the_old_rules(clean_server) -> None:
    """A broken RULES_UPDATE under load must not take the night down.

    "After a failed RULES_UPDATE the previous ruleset stays in force."
    """
    session_id = "S-RULES-FAIL"
    with httpx.Client(base_url=clean_server.base_url, timeout=30.0) as client:
        post_event(client, make_session_start(session_id=session_id))
        post_event(
            client, make_login(2, session_id=session_id, ts="2026-12-10T22:40:00+06:00")
        )

    broken = make_rules_update(
        3, session_id=session_id, ts="2026-12-10T23:10:00+06:00"
    )
    broken["rules"] = {"version": "R-BAD", "default": {"decision": "APPROVE", "reason": "NONE"}, "rules": [{"id": "R-BAD", "priority": 1, "enabled": True, "text": "If the amount is more than then decline it."}]}

    with httpx.Client(base_url=clean_server.base_url, timeout=30.0) as client:
        status, body, _ = post_event(client, broken)
        assert status == 422
        assert body["error"] == "COMPILATION_FAILED"

    import app.main as main_module

    session = main_module.store.get(session_id)
    assert session is not None
    assert session.rules_compiled is True
    assert session.ruleset is not None, "the previous ruleset must stay in force"


# ---------------------------------------------------------------------------
# 6. No lost events, no duplicated ledger operations
# ---------------------------------------------------------------------------


def test_no_event_is_lost_under_concurrent_delivery(clean_server) -> None:
    """Thirty events of one night, all sent at once.

    "Rush hour size up to about 30 requests."  Every event must be answered
    and the night's history must contain every seq exactly once.
    """
    session_id = "S-RUSH"
    total = 30

    with httpx.Client(base_url=clean_server.base_url, timeout=30.0) as client:
        status, _, _ = post_event(client, make_session_start(session_id=session_id))
        assert status == 200

    events = []
    for seq in range(2, total + 1):
        events.append(
            make_card_txn(seq, session_id=session_id, ts="2026-12-10T23:20:00+06:00")
        )

    outcomes = run_concurrent_batch(
        clean_server.base_url, [[event] for event in events]
    )

    statuses = [status for status, _, _ in outcomes]
    assert all(200 <= status < 300 for status in statuses), statuses

    import app.main as main_module

    session = main_module.store.get(session_id)
    assert session is not None
    assert session.next_expected_seq == total + 1, session.next_expected_seq
    assert session.pending == {}, session.pending

    history_seqs = [event.seq for event in session.history.events]
    assert history_seqs == sorted(history_seqs), history_seqs
    assert len(history_seqs) == len(set(history_seqs)), "an event was recorded twice"
    assert set(history_seqs) == set(range(1, total + 1)), sorted(history_seqs)

    # Every seq got exactly one stored response.
    assert set(session.responses) == set(range(1, total + 1)), sorted(session.responses)


def test_money_is_applied_exactly_once_under_concurrency(clean_server) -> None:
    """One transfer, delivered twenty times at once.

    The balance must move once, not twenty times.
    """
    session_id = "S-LEDGER"
    start_balance = 8000000
    amount = 15000

    with httpx.Client(base_url=clean_server.base_url, timeout=30.0) as client:
        post_event(client, make_session_start(session_id=session_id))
        post_event(
            client, make_login(2, session_id=session_id, ts="2026-12-10T22:40:00+06:00")
        )
        post_event(
            client, make_sim_swap(3, session_id=session_id, ts="2026-12-10T23:05:00+06:00")
        )

    transfer = make_transfer(
        4, session_id=session_id, ts="2026-12-10T23:20:00+06:00", amount=amount
    )

    outcomes = run_concurrent_batch(
        clean_server.base_url, [[transfer] for _ in range(20)]
    )

    statuses = [status for status, _, _ in outcomes]
    assert all(status == 200 for status in statuses), statuses

    bodies = [body for _, body, _ in outcomes]
    assert all(body == bodies[0] for body in bodies), "duplicates disagreed"

    import app.main as main_module

    session = main_module.store.get(session_id)
    assert session is not None
    balance = session.balance_of("A-113")

    if bodies[0]["decision"] in {"APPROVE", "HOLD"}:
        assert balance == start_balance - amount, (
            f"balance {balance}, expected {start_balance - amount}"
        )
    else:
        assert balance == start_balance, balance

    # One history entry for that seq.
    seq_four = [event for event in session.history.events if event.seq == 4]
    assert len(seq_four) == 1, seq_four


def test_concurrent_requests_to_the_same_session_do_not_corrupt_it(clean_server) -> None:
    """A long night hammered from many threads at once.

    The session's own bookkeeping must stay consistent: next seq, pending
    buffer, given-up set, responses map and history.
    """
    session_id = "S-HAMMER"
    total = 40

    with httpx.Client(base_url=clean_server.base_url, timeout=30.0) as client:
        post_event(client, make_session_start(session_id=session_id))

    events = [
        make_card_txn(seq, session_id=session_id, ts="2026-12-10T23:20:00+06:00")
        for seq in range(2, total + 1)
    ]

    result = run_load(clean_server.base_url, events, concurrency=30)

    assert result.errors == [], result.errors
    assert result.failures == 0, result.summary()

    import app.main as main_module

    session = main_module.store.get(session_id)
    assert session is not None
    assert session.next_expected_seq == total + 1, session.next_expected_seq
    assert session.pending == {}, session.pending
    assert session.given_up == set(), session.given_up
    assert set(session.responses) == set(range(1, total + 1)), sorted(session.responses)

    history_seqs = [event.seq for event in session.history.events]
    assert history_seqs == sorted(history_seqs), history_seqs
    assert len(history_seqs) == len(set(history_seqs)), "an event was recorded twice"

    print(f"\nhammered night: {result.summary()}")


def test_a_stale_event_arriving_late_is_refused(clean_server) -> None:
    """A seq the night already gave up on must not be accepted late.

    "STALE_SEQ -- An event arrives after the night has already moved past
    its seq without it."
    """
    session_id = "S-STALE"
    with httpx.Client(base_url=clean_server.base_url, timeout=30.0) as client:
        post_event(client, make_session_start(session_id=session_id))
        # seq 2 never arrives; seq 3 does and takes the night past it.
        status, body, elapsed = post_event(
            client, make_login(3, session_id=session_id, ts="2026-12-10T22:45:00+06:00")
        )
        assert status == 200, body
        # The night waited for the gap, then gave seq 2 up.
        assert elapsed < ENFORCED_TIMEOUT_S * 1000.0

    import app.main as main_module

    session = main_module.store.get(session_id)
    assert session is not None
    assert 2 in session.given_up, session.given_up

    # Now seq 2 arrives late: it must be refused, not processed.
    with httpx.Client(base_url=clean_server.base_url, timeout=30.0) as client:
        status, body, _ = post_event(
            client, make_login(2, session_id=session_id, ts="2026-12-10T22:40:00+06:00")
        )

    assert status == 409, (status, body)
    assert body["error"] == "STALE_SEQ", body
