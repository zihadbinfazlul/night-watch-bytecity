"""Live smoke test against a running Uvicorn server.

Usage:  python tests/live_smoke.py http://127.0.0.1:8099

This talks to the service over real HTTP -- no TestClient -- so it proves the
deployed shape works: the health probe, a whole night of events, an error
case, and the shapes of the answers.
"""

from __future__ import annotations

import json
import sys
import uuid

import httpx

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8099"
SESSION_ID = "S-LIVE-" + uuid.uuid4().hex[:8]

CUSTOMER = {
    "id": "C-113",
    "segment": "SALARIED",
    "age_band": "26-35",
    "account_age_days": 1460,
    "last_active_days": 1,
    "avg_monthly_out": 30000,
    "home_geo": "Rajshahi",
}

RULES = {
    "version": "R-1",
    "default": {"decision": "APPROVE", "reason": "NONE"},
    "rules": [
        {
            "id": "R-BIG-OUT",
            "priority": 10,
            "enabled": True,
            "text": (
                "If the amount is at least 50000 Taka, hold it for the "
                "analysts as a social engineering scam, and keep checking "
                "the rest."
            ),
        }
    ],
}


def envelope(seq: int, etype: str, ts: str, **extra) -> dict:
    event = {
        "session_id": SESSION_ID,
        "seq": seq,
        "type": etype,
        "ts": ts,
        "received_at": ts,
    }
    event.update(extra)
    return event


def main() -> int:
    failures: list[str] = []
    with httpx.Client(base_url=BASE, timeout=20.0) as client:
        health = client.get("/health")
        print(f"GET /health -> {health.status_code} {health.text}")
        if health.status_code != 200:
            failures.append("health did not return 200")
        if health.json() != {"status": "ok"}:
            failures.append(f"health body unexpected: {health.text}")

        start = client.post(
            "/decide",
            json=envelope(
                1,
                "SESSION_START",
                "2026-12-10T22:30:00+06:00",
                config={
                    "night_start": "2026-12-10T22:30:00+06:00",
                    "night_end": "2026-12-11T04:00:00+06:00",
                    "hold_capacity_per_hour": 5,
                    "gap_timeout_ms": 1500,
                    "accounts": [
                        {"account_id": "A-113", "customer_id": "C-113", "balance": 80000}
                    ],
                    "rules": RULES,
                },
            ),
        )
        print(f"POST /decide SESSION_START -> {start.status_code} {start.text}")
        if start.status_code != 200:
            failures.append("SESSION_START was not accepted")

        transfer = client.post(
            "/decide",
            json=envelope(
                2,
                "TRANSFER",
                "2026-12-10T22:40:00+06:00",
                customer=CUSTOMER,
                account_id="A-113",
                amount=10000,
                rail="NPSB",
                device_id="D-ff02",
                geo="Dhaka",
                counterparty={
                    "account_id": "X-771",
                    "bank": "Eastern Bank",
                    "name": "Rakib Traders",
                    "first_seen": None,
                },
                memo="invest bonus",
            ),
        )
        print(f"POST /decide TRANSFER -> {transfer.status_code} {transfer.text}")
        if transfer.status_code != 200:
            failures.append("TRANSFER was not accepted")
        else:
            body = transfer.json()
            if body.get("balance_after") != 70000:
                failures.append(f"balance_after wrong: {body.get('balance_after')}")
            for field in ("decision", "reason_codes", "matched_rules", "actions",
                          "balance_after", "facts", "explanation"):
                if field not in body:
                    failures.append(f"money response missing {field}")

        big = client.post(
            "/decide",
            json=envelope(
                3,
                "TRANSFER",
                "2026-12-10T22:50:00+06:00",
                customer=CUSTOMER,
                account_id="A-113",
                amount=60000,
                rail="NPSB",
                device_id="D-ff02",
                geo="Dhaka",
                counterparty={
                    "account_id": "X-771",
                    "bank": "Eastern Bank",
                    "name": "Rakib Traders",
                    "first_seen": None,
                },
            ),
        )
        print(f"POST /decide big TRANSFER -> {big.status_code} {big.text}")
        if big.status_code != 200:
            failures.append("big TRANSFER was not accepted")
        elif big.json().get("decision") != "HOLD":
            failures.append(f"rule did not HOLD: {big.json()}")

        malformed = client.post(
            "/decide",
            content=b"{not json",
            headers={"content-type": "application/json"},
        )
        print(f"POST /decide malformed -> {malformed.status_code} {malformed.text}")
        if malformed.status_code != 400:
            failures.append("malformed JSON did not return 400")
        if malformed.json() != {"error": "MALFORMED_JSON"}:
            failures.append(f"malformed body unexpected: {malformed.text}")

        unknown = client.post(
            "/decide",
            json=envelope(2, "LOGIN", "2026-12-10T23:00:00+06:00",
                          session_id="S-NOPE", customer=CUSTOMER,
                          device_id="D-1", geo="Dhaka", success=True),
        )
        print(f"POST /decide unknown session -> {unknown.status_code} {unknown.text}")
        if unknown.status_code != 400:
            failures.append("unknown session did not return 400")
        if unknown.json() != {"error": "UNKNOWN_SESSION"}:
            failures.append(f"unknown-session body unexpected: {unknown.text}")

        unknown_type = client.post(
            "/decide",
            json=envelope(4, "TELEPORT", "2026-12-10T23:10:00+06:00"),
        )
        print(f"POST /decide unknown type -> {unknown_type.status_code} {unknown_type.text}")
        if unknown_type.status_code != 400:
            failures.append("unknown type did not return 400")
        if unknown_type.json() != {"error": "UNKNOWN_TYPE"}:
            failures.append(f"unknown-type body unexpected: {unknown_type.text}")

    if failures:
        print("\nFAILURES:")
        for line in failures:
            print(f"  - {line}")
        return 1

    print("\nLIVE SMOKE OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
