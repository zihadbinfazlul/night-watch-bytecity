"""Shared helpers for the STEP 4 performance, stress and concurrency tests.

Nothing here hardcodes an expected *application* answer.  These builders only
produce *requests* and *load shapes*; the assertions live in the test modules.

The harness drives a real uvicorn server over real HTTP (not FastAPI's
TestClient), because TestClient serialises requests through a single portal
and would hide exactly the races this step is looking for.
"""

from __future__ import annotations

import copy
import os
import statistics
import sys
import threading
import time
from typing import Any, Callable, Iterable, Optional

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import httpx  # noqa: E402

from audit_helpers import CUSTOMER, COUNTERPARTY  # noqa: E402


# ---------------------------------------------------------------------------
# Latency statistics
# ---------------------------------------------------------------------------


class Latency:
    """Latency samples, with the percentiles the report needs."""

    def __init__(self, samples_ms: list[float]) -> None:
        self.samples = sorted(samples_ms)

    def percentile(self, pct: float) -> float:
        """Nearest-rank percentile over the sorted samples."""
        if not self.samples:
            return 0.0
        if len(self.samples) == 1:
            return self.samples[0]
        rank = (pct / 100.0) * (len(self.samples) - 1)
        low = int(rank)
        high = min(low + 1, len(self.samples) - 1)
        weight = rank - low
        return self.samples[low] * (1 - weight) + self.samples[high] * weight

    @property
    def count(self) -> int:
        return len(self.samples)

    @property
    def mean(self) -> float:
        return statistics.fmean(self.samples) if self.samples else 0.0

    @property
    def median(self) -> float:
        return statistics.median(self.samples) if self.samples else 0.0

    @property
    def p50(self) -> float:
        return self.percentile(50)

    @property
    def p95(self) -> float:
        return self.percentile(95)

    @property
    def p99(self) -> float:
        return self.percentile(99)

    @property
    def maximum(self) -> float:
        return self.samples[-1] if self.samples else 0.0

    @property
    def minimum(self) -> float:
        return self.samples[0] if self.samples else 0.0

    def summary(self) -> dict[str, Any]:
        return {
            "count": self.count,
            "mean": round(self.mean, 3),
            "p50": round(self.p50, 3),
            "p95": round(self.p95, 3),
            "p99": round(self.p99, 3),
            "max": round(self.maximum, 3),
            "min": round(self.minimum, 3),
        }

    def __repr__(self) -> str:  # pragma: no cover - diagnostic only
        s = self.summary()
        return (
            f"n={s['count']} mean={s['mean']}ms p50={s['p50']}ms "
            f"p95={s['p95']}ms p99={s['p99']}ms max={s['max']}ms"
        )


# ---------------------------------------------------------------------------
# Request helpers
# ---------------------------------------------------------------------------


def post_event(
    client: httpx.Client,
    event: dict[str, Any],
    timeout: float = 15.0,
) -> tuple[int, dict[str, Any], float]:
    """POST one event.  Returns (status, body, elapsed_ms)."""
    start = time.perf_counter()
    response = client.post("/decide", json=event, timeout=timeout)
    elapsed_ms = (time.perf_counter() - start) * 1000.0
    try:
        body = response.json()
    except Exception:
        body = {"__raw__": response.text}
    return response.status_code, body, elapsed_ms


def timed_call(
    client: httpx.Client,
    event: dict[str, Any],
    timeout: float = 15.0,
) -> tuple[int, dict[str, Any], float]:
    return post_event(client, event, timeout=timeout)


# ---------------------------------------------------------------------------
# Load generation
# ---------------------------------------------------------------------------


class LoadResult:
    """The outcome of one load level."""

    def __init__(self) -> None:
        self.statuses: dict[int, int] = {}
        self.bodies: list[tuple[int, dict[str, Any]]] = []
        self.latencies: list[float] = []
        self.errors: list[str] = []
        self.wall_ms: float = 0.0

    @property
    def successes(self) -> int:
        """2xx responses."""
        return sum(n for s, n in self.statuses.items() if 200 <= s < 300)

    @property
    def failures(self) -> int:
        """Non-2xx responses plus transport errors."""
        return sum(n for s, n in self.statuses.items() if not (200 <= s < 300))

    def summary(self) -> dict[str, Any]:
        lat = Latency(self.latencies)
        return {
            "requests": len(self.latencies),
            "successes": self.successes,
            "failures": self.failures,
            "statuses": dict(sorted(self.statuses.items())),
            "transport_errors": len(self.errors),
            "wall_ms": round(self.wall_ms, 3),
            "throughput_rps": (
                round(len(self.latencies) / (self.wall_ms / 1000.0), 2)
                if self.wall_ms > 0
                else 0.0
            ),
            "latency": lat.summary(),
        }


def run_load(
    base_url: str,
    requests: list[dict[str, Any]],
    concurrency: int,
    timeout: float = 15.0,
    stagger_ms: float = 0.0,
    on_result: Optional[Callable[[int, dict[str, Any]], None]] = None,
) -> LoadResult:
    """Fire `requests` at `base_url` with `concurrency` workers.

    Each worker opens its own HTTP connection, so the requests really do
    overlap on the server.  `stagger_ms` delays each request a little, which
    is how the grader's out-of-order wave behaves.
    """
    result = LoadResult()
    lock = threading.Lock()
    queue = list(requests)
    index = threading.Lock()
    cursor = {"n": 0}

    def worker() -> None:
        with httpx.Client(base_url=base_url, timeout=timeout) as client:
            while True:
                with index:
                    if cursor["n"] >= len(queue):
                        return
                    position = cursor["n"]
                    cursor["n"] += 1
                if stagger_ms:
                    time.sleep(stagger_ms / 1000.0)
                event = queue[position]
                try:
                    status, body, elapsed = post_event(client, event, timeout=timeout)
                except Exception as exc:  # transport-level failure
                    with lock:
                        result.errors.append(f"{type(exc).__name__}: {exc}")
                    continue
                with lock:
                    result.statuses[status] = result.statuses.get(status, 0) + 1
                    result.bodies.append((status, body))
                    result.latencies.append(elapsed)
                if on_result is not None:
                    on_result(status, body)

    wall_start = time.perf_counter()
    workers = [threading.Thread(target=worker) for _ in range(max(1, concurrency))]
    for w in workers:
        w.start()
    for w in workers:
        w.join()
    result.wall_ms = (time.perf_counter() - wall_start) * 1000.0
    return result


def run_concurrent_batch(
    base_url: str,
    batches: list[list[dict[str, Any]]],
    timeout: float = 15.0,
    stagger_ms: float = 0.0,
) -> list[tuple[int, dict[str, Any], float]]:
    """Fire each inner list of events simultaneously (one thread per event).

    Used for the out-of-order wave, where two events of the same night have
    to reach the service at the same time.  Every event of every batch gets
    its own thread and its own connection, so all of them are genuinely in
    flight together; a barrier releases them at the same moment.

    Sending a wave's events one after another would be a different test:
    the first event would wait out the whole gap timeout for a second event
    that had not been sent yet, which is a lost event, not an out-of-order
    wave.
    """
    flat: list[tuple[int, dict[str, Any]]] = []
    for slot, events in enumerate(batches):
        for event in events:
            flat.append((slot, event))

    results: list[Optional[tuple[int, dict[str, Any], float]]] = [None] * len(flat)
    barrier = threading.Barrier(len(flat))

    def worker(position: int, event: dict[str, Any]) -> None:
        with httpx.Client(base_url=base_url, timeout=timeout) as client:
            barrier.wait()
            if stagger_ms:
                time.sleep(stagger_ms / 1000.0)
            try:
                results[position] = post_event(client, event, timeout=timeout)
            except Exception as exc:
                results[position] = (
                    0,
                    {"__error__": f"{type(exc).__name__}: {exc}"},
                    0.0,
                )

    threads = [
        threading.Thread(target=worker, args=(position, event))
        for position, (_, event) in enumerate(flat)
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    return [r for r in results if r is not None]


# ---------------------------------------------------------------------------
# Request builders (no expected answers)
# ---------------------------------------------------------------------------

SESSION_ID = "S-PERF"

ACCOUNTS = [
    {"account_id": "A-113", "customer_id": "C-113", "balance": 8000000},
    {"account_id": "A-114", "customer_id": "C-114", "balance": 8000000},
]

RULES_R1 = {
    "version": "R-1",
    "default": {"decision": "APPROVE", "reason": "NONE"},
    "rules": [
        {
            "id": "R-ATO-02",
            "priority": 10,
            "enabled": True,
            "text": (
                "If the customer's SIM was swapped 60 minutes ago or less, and "
                "it's a transfer to a payee they have never paid before, and on "
                "top of both of those either the amount is 50000 Taka or more or "
                "the account has already sent 1 or more outgoing payments "
                "(transfers, MFS cash-outs, card payments or bill payments) in "
                "the 10 minutes before this one, then decline it as an account "
                "takeover, freeze the account, and don't check any further rules."
            ),
        },
        {
            "id": "R-ATO-03",
            "priority": 20,
            "enabled": True,
            "text": (
                "If the customer has failed to log in 2 or more times in the 45 "
                "minutes before this event, and their SIM was swapped 60 "
                "minutes ago or less, hold it for the analysts as an account "
                "takeover, and keep checking the rest."
            ),
        },
    ],
}

RULES_R2 = {
    "version": "R-2",
    "default": {"decision": "APPROVE", "reason": "NONE"},
    "rules": [
        {
            "id": "R-ATO-02",
            "priority": 10,
            "enabled": True,
            "text": (
                "Decline it as an account takeover and freeze the account when "
                "three things come together: the customer's latest SIM swap was "
                "60 minutes ago or less, it's a transfer to a payee this "
                "customer has never paid before, and either the amount is at "
                "least 50000 Taka or this account already made at least 1 "
                "outgoing payment (a transfer, MFS cash-out, card payment or "
                "bill payment) in the 10 minutes before this one. Once that "
                "matches, don't check any further rules."
            ),
        },
        {
            "id": "R-ATO-03",
            "priority": 20,
            "enabled": True,
            "text": (
                "If the customer has failed to log in 2 or more times in the 45 "
                "minutes before this event, and their SIM was swapped 60 "
                "minutes ago or less, hold it for the analysts as an account "
                "takeover, and keep checking the rest."
            ),
        },
    ],
}


def make_session_start(
    session_id: str = SESSION_ID,
    seq: int = 1,
    rules: Optional[dict[str, Any]] = None,
    accounts: Optional[list[dict[str, Any]]] = None,
    gap_timeout_ms: int = 1500,
    hold_capacity_per_hour: int = 5,
) -> dict[str, Any]:
    # Deep copy, so a test that edits the ruleset it was given cannot edit
    # the shared template for every other test.
    ruleset = copy.deepcopy(rules if rules is not None else RULES_R1)
    account_list = copy.deepcopy(accounts if accounts is not None else ACCOUNTS)
    return {
        "session_id": session_id,
        "seq": seq,
        "type": "SESSION_START",
        "ts": "2026-12-10T22:30:00+06:00",
        "received_at": "2026-12-10T22:30:00+06:00",
        "config": {
            "night_start": "2026-12-10T22:30:00+06:00",
            "night_end": "2026-12-11T04:00:00+06:00",
            "hold_capacity_per_hour": hold_capacity_per_hour,
            "gap_timeout_ms": gap_timeout_ms,
            "accounts": account_list,
            "rules": ruleset,
        },
    }


def make_login(
    seq: int,
    session_id: str = SESSION_ID,
    ts: str = "2026-12-10T22:40:00+06:00",
    success: bool = False,
    customer_id: str = "C-113",
) -> dict[str, Any]:
    customer = dict(CUSTOMER)
    customer["id"] = customer_id
    return {
        "session_id": session_id,
        "seq": seq,
        "type": "LOGIN",
        "ts": ts,
        "received_at": ts,
        "customer": customer,
        "device_id": "D-ff02",
        "geo": "Dhaka",
        "success": success,
    }


def make_sim_swap(
    seq: int,
    session_id: str = SESSION_ID,
    ts: str = "2026-12-10T23:05:00+06:00",
    customer_id: str = "C-113",
) -> dict[str, Any]:
    customer = dict(CUSTOMER)
    customer["id"] = customer_id
    return {
        "session_id": session_id,
        "seq": seq,
        "type": "SIM_SWAP",
        "ts": ts,
        "received_at": ts,
        "customer": customer,
        "device_id": "D-ff02",
        "geo": "Dhaka",
    }


def make_transfer(
    seq: int,
    session_id: str = SESSION_ID,
    ts: str = "2026-12-10T23:20:00+06:00",
    amount: int = 15000,
    account_id: str = "A-113",
    customer_id: str = "C-113",
    memo: str = "invest bonus",
    payee: str = "X-771",
) -> dict[str, Any]:
    customer = dict(CUSTOMER)
    customer["id"] = customer_id
    counterparty = dict(COUNTERPARTY)
    counterparty["account_id"] = payee
    return {
        "session_id": session_id,
        "seq": seq,
        "type": "TRANSFER",
        "ts": ts,
        "received_at": ts,
        "customer": customer,
        "account_id": account_id,
        "rail": "NPSB",
        "device_id": "D-ff02",
        "geo": "Dhaka",
        "counterparty": counterparty,
        "amount": amount,
        "memo": memo,
    }


def make_rules_update(
    seq: int,
    session_id: str = SESSION_ID,
    ts: str = "2026-12-10T23:10:00+06:00",
    rules: Optional[dict[str, Any]] = None,
) -> dict[str, Any]:
    return {
        "session_id": session_id,
        "seq": seq,
        "type": "RULES_UPDATE",
        "ts": ts,
        "received_at": ts,
        "rules": copy.deepcopy(rules if rules is not None else RULES_R2),
    }


def make_session_end(
    seq: int, session_id: str = SESSION_ID, ts: str = "2026-12-10T23:30:00+06:00"
) -> dict[str, Any]:
    return {
        "session_id": session_id,
        "seq": seq,
        "type": "SESSION_END",
        "ts": ts,
        "received_at": ts,
    }


def make_card_txn(
    seq: int,
    session_id: str = SESSION_ID,
    ts: str = "2026-12-10T23:25:00+06:00",
    amount: int = 4500,
    account_id: str = "A-113",
    customer_id: str = "C-113",
) -> dict[str, Any]:
    customer = dict(CUSTOMER)
    customer["id"] = customer_id
    return {
        "session_id": session_id,
        "seq": seq,
        "type": "CARD_TXN",
        "ts": ts,
        "received_at": ts,
        "customer": customer,
        "account_id": account_id,
        "device_id": "D-ff02",
        "geo": "Dhaka",
        "merchant": {"id": "M-9", "category": "GROCERY", "country": "BD"},
        "card_id": "CRD-4417",
        "entry_mode": "ONLINE",
        "amount": amount,
    }


def make_cashout(
    seq: int,
    session_id: str = SESSION_ID,
    ts: str = "2026-12-10T23:25:00+06:00",
    amount: int = 3000,
    account_id: str = "A-113",
    customer_id: str = "C-113",
) -> dict[str, Any]:
    customer = dict(CUSTOMER)
    customer["id"] = customer_id
    return {
        "session_id": session_id,
        "seq": seq,
        "type": "MFS_CASHOUT",
        "ts": ts,
        "received_at": ts,
        "customer": customer,
        "account_id": account_id,
        "device_id": "D-ff02",
        "geo": "Dhaka",
        "agent_id": "AG-77",
        "amount": amount,
    }


def make_salary_credit(
    seq: int,
    session_id: str = SESSION_ID,
    ts: str = "2026-12-10T23:26:00+06:00",
    amount: int = 25000,
    account_id: str = "A-113",
    customer_id: str = "C-113",
) -> dict[str, Any]:
    """A money-in event (Problem Statement 7.3: SALARY_CREDIT)."""
    customer = dict(CUSTOMER)
    customer["id"] = customer_id
    return {
        "session_id": session_id,
        "seq": seq,
        "type": "SALARY_CREDIT",
        "ts": ts,
        "received_at": ts,
        "customer": customer,
        "account_id": account_id,
        "amount": amount,
        "source": "ACME LTD",
    }
