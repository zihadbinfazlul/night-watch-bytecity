"""Shared builders for the API contract, validation and error-handling audit.

Nothing here hardcodes an expected response.  The builders only produce
*requests*; what the service must answer is written in the tests themselves,
and where the official dataset carries an expectation it is read from the
file rather than typed in.
"""

from __future__ import annotations

import os
import sys
from typing import Any

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from fastapi.testclient import TestClient

import app.main as main_module
from app.main import app

NIGHT0_PATH = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    "docs",
    "extracted",
    "problem_set",
    "Night_Watch_Night_0.json",
)

# The documented error codes and their statuses (Problem Statement 8.4).
ERROR_STATUS = {
    "MALFORMED_JSON": 400,
    "MISSING_FIELD": 400,
    "INVALID_FIELD": 400,
    "UNKNOWN_TYPE": 400,
    "UNKNOWN_SESSION": 400,
    "UNKNOWN_ACCOUNT": 400,
    "PAYLOAD_MISMATCH": 409,
    "STALE_SEQ": 409,
    "COMPILATION_FAILED": 422,
}

# The documented response fields (Problem Statement 8.1 / 8.2).
MONEY_RESPONSE_FIELDS = {
    "decision",
    "reason_codes",
    "matched_rules",
    "actions",
    "balance_after",
    "facts",
    "explanation",
}
ACK_RESPONSE_FIELDS = {"decision", "reason_codes", "matched_rules", "actions"}


@pytest.fixture()
def client() -> TestClient:
    """A client onto a service with no sessions in it."""
    main_module.store = type(main_module.store)()
    main_module.orchestrator = type(main_module.orchestrator)(main_module.store)
    return TestClient(app)


# ---------------------------------------------------------------------------
# Request builders
# ---------------------------------------------------------------------------

CUSTOMER = {
    "id": "C-113",
    "segment": "SALARIED",
    "age_band": "26-35",
    "account_age_days": 1460,
    "last_active_days": 1,
    "avg_monthly_out": 30000,
    "home_geo": "Rajshahi",
}

COUNTERPARTY = {
    "account_id": "X-771",
    "bank": "Eastern Bank",
    "name": "Rakib Traders",
    "first_seen": None,
}

MERCHANT = {"id": "M-9", "category": "GROCERY", "country": "BD"}

BENEFICIARY = {"account_id": "X-771", "bank": "Eastern Bank", "name": "Rakib"}


def envelope(seq: int = 2, etype: str = "LOGIN", **overrides: Any) -> dict[str, Any]:
    """A valid envelope with a given seq and type."""
    event: dict[str, Any] = {
        "session_id": "S-AUDIT",
        "seq": seq,
        "type": etype,
        "ts": "2026-12-10T22:40:00+06:00",
        "received_at": "2026-12-10T22:40:02+06:00",
    }
    event.update(overrides)
    return event


def login_event(seq: int = 2, **overrides: Any) -> dict[str, Any]:
    event = envelope(seq, "LOGIN")
    event.update(
        {
            "customer": dict(CUSTOMER),
            "device_id": "D-ff02",
            "geo": "Dhaka",
            "success": False,
        }
    )
    event.update(overrides)
    return event


def transfer_event(seq: int = 2, **overrides: Any) -> dict[str, Any]:
    event = envelope(seq, "TRANSFER")
    event.update(
        {
            "customer": dict(CUSTOMER),
            "account_id": "A-113",
            "amount": 15000,
            "rail": "NPSB",
            "device_id": "D-ff02",
            "geo": "Dhaka",
            "counterparty": dict(COUNTERPARTY),
        }
    )
    event.update(overrides)
    return event


def session_start(
    session_id: str = "S-AUDIT",
    seq: int = 1,
    rules: list[dict[str, Any]] | None = None,
    accounts: list[dict[str, Any]] | None = None,
    **config_overrides: Any,
) -> dict[str, Any]:
    config: dict[str, Any] = {
        "night_start": "2026-12-10T22:30:00+06:00",
        "night_end": "2026-12-11T04:00:00+06:00",
        "hold_capacity_per_hour": 5,
        "gap_timeout_ms": 1500,
        "accounts": accounts
        if accounts is not None
        else [{"account_id": "A-113", "customer_id": "C-113", "balance": 80000}],
        "rules": {
            "version": "R-1",
            "default": {"decision": "APPROVE", "reason": "NONE"},
            "rules": rules if rules is not None else [],
        },
    }
    config.update(config_overrides)
    return {
        "session_id": session_id,
        "seq": seq,
        "type": "SESSION_START",
        "ts": "2026-12-10T22:30:00+06:00",
        "received_at": "2026-12-10T22:30:00+06:00",
        "config": config,
    }


def start_night(client: TestClient, **kwargs: Any) -> Any:
    """Send a SESSION_START and return the response."""
    return client.post("/decide", json=session_start(**kwargs))
