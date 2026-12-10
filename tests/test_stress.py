"""STEP 4 -- TASK 3: stress testing.

Controlled load at rising concurrency levels: 1, 5, 10, 25 and 50 workers.
Each level runs the same shape of work, so the numbers are comparable and
any degradation is visible.

The statement says "Rush hour size up to about 30 requests" (6.2), so the
25 and 50 levels are above what the grader promises; they are here to find
the point where the service stops coping, not to prove it can.

Every level records:
  * how many requests succeeded and failed;
  * the HTTP status distribution;
  * P50 / P95 / P99 / max latency;
  * any unexpected exception.
"""

from __future__ import annotations

import httpx
import pytest

from perf_helpers import (
    Latency,
    LoadResult,
    make_card_txn,
    make_login,
    make_salary_credit,
    make_session_end,
    make_session_start,
    make_sim_swap,
    make_transfer,
    post_event,
    run_load,
)

ENFORCED_TIMEOUT_S = 8.0

# The concurrency levels the task asks for.
LEVELS = (1, 5, 10, 25, 50)

# How many requests each level sends.  Small enough not to overload the
# machine, large enough to be meaningful.
REQUESTS_PER_LEVEL = 60

# "Rush hour size up to about 30 requests" (Problem Statement 6.2).
RUSH_HOUR_SIZE = 30


def build_nights(count: int) -> list[list[dict]]:
    """`count` independent nights, each with a start and five events."""
    nights: list[list[dict]] = []
    for index in range(count):
        session_id = f"S-STRESS-{index}"
        nights.append(
            [
                make_session_start(session_id=session_id),
                make_login(
                    2, session_id=session_id, ts="2026-12-10T22:40:00+06:00"
                ),
                make_login(
                    3, session_id=session_id, ts="2026-12-10T22:45:00+06:00"
                ),
                make_sim_swap(
                    4, session_id=session_id, ts="2026-12-10T23:05:00+06:00"
                ),
                make_transfer(
                    5, session_id=session_id, ts="2026-12-10T23:20:00+06:00"
                ),
                make_session_end(6, session_id=session_id),
            ]
        )
    return nights


def run_level(base_url: str, concurrency: int) -> dict:
    """Run one stress level and return its summary."""
    # Enough nights that no single night is the bottleneck.
    nights = build_nights(REQUESTS_PER_LEVEL // 6 + 1)

    # The grader sends SESSION_START alone and waits for its ACK, so the
    # starts go first.
    starts = [night[0] for night in nights]
    start_result = run_load(base_url, starts, concurrency=concurrency)

    rest = [event for night in nights for event in night[1:]]
    result = run_load(base_url, rest, concurrency=concurrency)

    # Fold the two phases together for the level's numbers.
    merged: dict[int, int] = dict(start_result.statuses)
    for status, count in result.statuses.items():
        merged[status] = merged.get(status, 0) + count

    combined = LoadResult()
    combined.statuses = merged
    combined.latencies = start_result.latencies + result.latencies
    combined.errors = start_result.errors + result.errors
    combined.wall_ms = start_result.wall_ms + result.wall_ms
    return combined.summary()


@pytest.mark.parametrize("concurrency", LEVELS)
def test_stress_level(clean_server, concurrency: int) -> None:
    """One concurrency level: no failed requests, no lost events."""
    summary = run_level(clean_server.base_url, concurrency)

    print(f"\nconcurrency={concurrency}: {summary}")

    assert summary["transport_errors"] == 0, summary
    assert summary["failures"] == 0, summary
    assert summary["successes"] == summary["requests"], summary
    assert summary["latency"]["max"] < ENFORCED_TIMEOUT_S * 1000.0, summary

    # The night's own bookkeeping must be intact at every level.
    import app.main as main_module

    for session in main_module.store.all_sessions():
        assert session.pending == {}, session.session_id
        assert session.given_up == set(), session.session_id
        assert session.next_expected_seq == 7, (
            session.session_id,
            session.next_expected_seq,
        )
        history_seqs = [event.seq for event in session.history.events]
        assert history_seqs == sorted(history_seqs), history_seqs
        assert len(history_seqs) == len(set(history_seqs)), (
            session.session_id,
            history_seqs,
        )


def test_stress_levels_do_not_degrade_the_service(clean_server) -> None:
    """Latency must not fall apart as concurrency rises.

    The service handles each request on its own worker thread, so the
    latency of one request should stay roughly flat while the throughput
    grows.  A 20x slowdown at 50 workers would be a real problem.
    """
    summaries = {}
    for concurrency in LEVELS:
        summaries[concurrency] = run_level(clean_server.base_url, concurrency)
        print(f"\nlevel {concurrency}: {summaries[concurrency]}")

    serial_p50 = summaries[1]["latency"]["p50"]
    worst_p50 = max(summaries[c]["latency"]["p50"] for c in LEVELS)

    # The p50 may grow with load, but it must stay far inside the 8 s
    # per-request limit and must not explode.
    assert worst_p50 < ENFORCED_TIMEOUT_S * 1000.0, summaries
    assert worst_p50 < max(serial_p50 * 20.0, 250.0), {
        "serial_p50": serial_p50,
        "worst_p50": worst_p50,
        "summaries": summaries,
    }

    for concurrency, summary in summaries.items():
        assert summary["failures"] == 0, (concurrency, summary)


def test_the_rush_hour_size_is_handled(clean_server) -> None:
    """Thirty requests at once, the size the statement promises."""
    nights = build_nights(RUSH_HOUR_SIZE)
    starts = [night[0] for night in nights]
    start_result = run_load(clean_server.base_url, starts, concurrency=RUSH_HOUR_SIZE)
    assert start_result.failures == 0, start_result.summary()

    rest = [event for night in nights for event in night[1:]]
    result = run_load(clean_server.base_url, rest, concurrency=RUSH_HOUR_SIZE)

    summary = result.summary()
    print(f"\nrush hour ({RUSH_HOUR_SIZE}): {summary}")

    assert result.errors == [], result.errors
    assert result.failures == 0, summary
    assert result.latencies and max(result.latencies) < ENFORCED_TIMEOUT_S * 1000.0


def test_a_night_under_load_keeps_its_money_consistent(clean_server) -> None:
    """Money events of one night, all at once, must add up exactly.

    Thirty transfers of 1000 Taka each against a balance of 8000000.  If
    the ledger is applied more than once or not at all, the final balance
    will not be the expected one.
    """
    session_id = "S-STRESS-MONEY"
    count = 30
    amount = 1000
    start_balance = 8000000

    with httpx.Client(base_url=clean_server.base_url, timeout=30.0) as client:
        status, _, _ = post_event(client, make_session_start(session_id=session_id))
        assert status == 200

    events = [
        make_card_txn(
            seq,
            session_id=session_id,
            ts="2026-12-10T23:20:00+06:00",
            amount=amount,
        )
        for seq in range(2, count + 2)
    ]

    result = run_load(clean_server.base_url, events, concurrency=count)
    summary = result.summary()
    print(f"\nmoney under load: {summary}")

    assert result.errors == [], result.errors
    assert result.failures == 0, summary

    import app.main as main_module

    session = main_module.store.get(session_id)
    assert session is not None
    assert session.next_expected_seq == count + 2, session.next_expected_seq

    history_seqs = [event.seq for event in session.history.events]
    assert len(history_seqs) == len(set(history_seqs)), history_seqs
    assert set(history_seqs) == set(range(1, count + 2)), sorted(history_seqs)

    # Every card transaction either approved (money out) or declined
    # (money in stays).  The balance must equal the start minus exactly the
    # money that actually left.
    spent = 0
    for seq, stored in session.responses.items():
        if seq == 1:
            continue
        body = stored.body
        if body.get("decision") == "APPROVE":
            spent += amount
    expected = start_balance - spent
    assert session.balance_of("A-113") == expected, (
        session.balance_of("A-113"),
        expected,
    )
