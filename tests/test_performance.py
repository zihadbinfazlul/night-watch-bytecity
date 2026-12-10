"""STEP 4 -- TASK 1: response time.

Measures POST /decide latency over a real HTTP server, on both kinds of
event:

  * "normal" events -- the cheap path: an ACK, no rule evaluation;
  * "rule" events -- the expensive path: a money event that goes through
    feature computation and the rule engine.

The statement's enforced limit is 8 s per /decide request
(Problem Statement 6.2), so that is the line every sample is checked against.
"""

from __future__ import annotations

import time

import httpx
import pytest

from perf_helpers import (
    Latency,
    make_card_txn,
    make_login,
    make_salary_credit,
    make_session_start,
    make_sim_swap,
    make_transfer,
    post_event,
)

# Problem Statement 6.2: "HTTP timeout per /decide request 8 s".
ENFORCED_TIMEOUT_S = 8.0

NORMAL_ITERATIONS = 200
RULE_ITERATIONS = 200


def _summary(latency: Latency) -> dict[str, float]:
    return latency.summary()


def test_health_endpoint_is_fast(clean_server) -> None:
    """GET /health answers well inside the 90 s readiness allowance."""
    samples = []
    with httpx.Client(base_url=clean_server.base_url, timeout=30.0) as client:
        for _ in range(50):
            start = time.perf_counter()
            response = client.get("/health")
            samples.append((time.perf_counter() - start) * 1000.0)
            assert response.status_code == 200

    latency = Latency(samples)
    assert latency.maximum < ENFORCED_TIMEOUT_S * 1000.0


def test_normal_event_latency(clean_server, http) -> None:
    """ACK-only events: the cheapest path the service has.

    Each event is a fresh night so the run measures the steady-state cost of
    the cheap path rather than one long night.
    """
    samples: list[float] = []
    with httpx.Client(base_url=clean_server.base_url, timeout=30.0) as client:
        for index in range(NORMAL_ITERATIONS):
            session_id = f"S-NORM-{index}"
            status, body, elapsed = post_event(
                client, make_session_start(session_id=session_id)
            )
            assert status == 200
            samples.append(elapsed)

    latency = Latency(samples)
    summary = _summary(latency)

    assert latency.count == NORMAL_ITERATIONS
    assert latency.maximum < ENFORCED_TIMEOUT_S * 1000.0, summary

    # Written out so the run's numbers are visible in the test log.
    print(f"\nnormal events: {summary}")


def test_rule_evaluating_event_latency(clean_server, http) -> None:
    """Money events that reach the feature engine and the rule engine.

    Each night runs the full documented shape: a SIM swap, a failed login
    and a transfer, so the transfer's facts are non-trivial and the rule
    engine has real work to do.
    """
    samples: list[float] = []
    with httpx.Client(base_url=clean_server.base_url, timeout=30.0) as client:
        for index in range(RULE_ITERATIONS):
            session_id = f"S-RULE-{index}"
            start = make_session_start(session_id=session_id)
            status, _, elapsed = post_event(client, start)
            assert status == 200
            samples.append(elapsed)

            status, _, elapsed = post_event(
                client, make_login(2, session_id=session_id, ts="2026-12-10T22:40:00+06:00")
            )
            assert status == 200
            samples.append(elapsed)

            status, _, elapsed = post_event(
                client, make_sim_swap(3, session_id=session_id, ts="2026-12-10T23:05:00+06:00")
            )
            assert status == 200
            samples.append(elapsed)

            status, _, elapsed = post_event(
                client, make_transfer(4, session_id=session_id, ts="2026-12-10T23:20:00+06:00")
            )
            assert status == 200
            samples.append(elapsed)

    latency = Latency(samples)
    summary = _summary(latency)

    assert latency.count == RULE_ITERATIONS * 4
    assert latency.maximum < ENFORCED_TIMEOUT_S * 1000.0, summary

    print(f"\nrule-evaluating events: {summary}")


def test_money_event_with_a_hold_is_answered(clean_server, http) -> None:
    """A HOLD path (rule matched, balance reserved) is also measured.

    This is the slowest normal path: the rule engine matched, the hold was
    reserved and the balance moved.
    """
    samples: list[float] = []
    with httpx.Client(base_url=clean_server.base_url, timeout=30.0) as client:
        for index in range(100):
            session_id = f"S-HOLD-{index}"
            post_event(client, make_session_start(session_id=session_id))
            post_event(
                client,
                make_login(
                    2, session_id=session_id, ts="2026-12-10T22:40:00+06:00"
                ),
            )
            post_event(
                client,
                make_login(
                    3,
                    session_id=session_id,
                    ts="2026-12-10T22:45:00+06:00",
                ),
            )
            post_event(
                client,
                make_sim_swap(
                    4, session_id=session_id, ts="2026-12-10T23:05:00+06:00"
                ),
            )
            status, body, elapsed = post_event(
                client,
                make_transfer(
                    5, session_id=session_id, ts="2026-12-10T23:20:00+06:00"
                ),
            )
            assert status == 200
            samples.append(elapsed)

    latency = Latency(samples)
    summary = _summary(latency)

    assert latency.count == 100
    assert latency.maximum < ENFORCED_TIMEOUT_S * 1000.0, summary

    print(f"\nhold path: {summary}")


def test_a_long_night_does_not_degrade(clean_server, http) -> None:
    """One night with many events: the per-event cost must not creep up.

    A history that grows with every event is the most likely source of a
    slow night, because the feature engine reads the history.
    """
    samples: list[float] = []
    session_id = "S-LONG"
    with httpx.Client(base_url=clean_server.base_url, timeout=30.0) as client:
        status, _, elapsed = post_event(client, make_session_start(session_id=session_id))
        assert status == 200
        samples.append(elapsed)

        for seq in range(2, 202):
            event = (
                make_card_txn(seq, session_id=session_id)
                if seq % 2 == 0
                else make_salary_credit(seq, session_id=session_id)
            )
            status, _, elapsed = post_event(client, event)
            assert status == 200
            samples.append(elapsed)

    latency = Latency(samples)
    summary = _summary(latency)

    # The first 10 samples are the early night, the last 10 the late night.
    early = Latency(samples[:10]).p50
    late = Latency(samples[-10:]).p50

    assert latency.maximum < ENFORCED_TIMEOUT_S * 1000.0, summary
    # A 10x growth in the median would be a real regression.
    assert late < max(early * 10.0, 50.0), {
        "early_p50": early,
        "late_p50": late,
    }

    print(f"\nlong night: {summary} early_p50={early} late_p50={late}")
