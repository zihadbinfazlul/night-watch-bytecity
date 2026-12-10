"""Security and production-hardening regression tests for NIGHT WATCH."""

from __future__ import annotations

import importlib
import json
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.engine.compiler import (
    CompilationError,
    MAX_CONDITION_DEPTH,
    MAX_RULE_TEXT_LENGTH,
    _find_postfix_operator,
    compile_rule_text,
)
from app.engine.ruleset import MAX_RULES_PER_RULESET, compile_ruleset
from app.orchestrator import SessionStore
from app.session import GivenUpSet
from audit_helpers import envelope, login_event, session_start, start_night


def test_postfix_operator_has_no_redos() -> None:
    """Pathological postfix inputs must finish in linear time (no catastrophic backtracking)."""
    adversarial = "1 " + ("a" * 80) + "! or less"
    started = time.perf_counter()
    result = _find_postfix_operator(adversarial)
    elapsed = time.perf_counter() - started
    assert result is None
    assert elapsed < 0.05


def test_deeply_nested_rule_returns_422_not_crash(client: TestClient) -> None:
    """Excessive 'not' nesting raises CompilationError -> 422 COMPILATION_FAILED."""
    deep_text = (
        "If "
        + ("it is not the case that " * (MAX_CONDITION_DEPTH + 10))
        + "the amount is at least 100 Taka, decline it as account takeover and stop."
    )
    event = session_start(
        rules={
            "version": "R-DEEP",
            "default": {"decision": "APPROVE", "reason": "NONE"},
            "rules": [
                {
                    "id": "R-1",
                    "priority": 1,
                    "enabled": True,
                    "text": deep_text,
                }
            ],
        }
    )
    resp = client.post("/decide", json=event)
    assert resp.status_code == 422
    assert resp.json() == {"error": "COMPILATION_FAILED"}


def test_oversized_rule_text_rejected_cleanly(client: TestClient) -> None:
    """Overly long rule text must fail compilation with 422, not hang."""
    huge_text = (
        "If the amount is at least 100 Taka, "
        + ("and the amount is at least 1 Taka " * 800)
        + "then decline it as account takeover and stop."
    )
    assert len(huge_text) > MAX_RULE_TEXT_LENGTH
    with pytest.raises(CompilationError):
        compile_rule_text("R-HUGE", huge_text)

    resp = client.post(
        "/decide",
        json=session_start(
            rules={
                "version": "R-HUGE",
                "default": {"decision": "APPROVE", "reason": "NONE"},
                "rules": [
                    {"id": "R-HUGE", "priority": 1, "enabled": True, "text": huge_text}
                ],
            }
        ),
    )
    assert resp.status_code == 422
    assert resp.json() == {"error": "COMPILATION_FAILED"}


def test_excessive_rule_count_rejected_cleanly() -> None:
    """Rulesets exceeding MAX_RULES_PER_RULESET raise CompilationError."""
    rules = [
        {
            "id": f"R-{i}",
            "priority": i,
            "enabled": True,
            "text": "If the amount is at least 100 Taka, hold it for the analysts as card testing and keep checking the rest.",
        }
        for i in range(MAX_RULES_PER_RULESET + 1)
    ]
    with pytest.raises(CompilationError):
        compile_ruleset(
            {
                "version": "R-MANY",
                "default": {"decision": "APPROVE", "reason": "NONE"},
                "rules": rules,
            }
        )


def test_huge_seq_jump_is_constant_memory_and_time(client: TestClient) -> None:
    """Skipping a huge sequence gap must not OOM or spin in _skip_missing."""
    start_night(client, gap_timeout_ms=10)
    started = time.perf_counter()
    resp = client.post("/decide", json=login_event(seq=10_000_000_000))
    elapsed = time.perf_counter() - started
    assert resp.status_code == 200
    assert resp.json()["decision"] == "ACK"
    assert elapsed < 1.0

    stale = client.post("/decide", json=login_event(seq=2))
    assert stale.status_code == 409
    assert stale.json() == {"error": "STALE_SEQ"}


def test_given_up_set_semantics() -> None:
    """GivenUpSet behaves like a set for empty equality and interval membership."""
    g = GivenUpSet()
    assert g == set()
    assert not g
    g.add_range(2, 100)
    assert g != set()
    assert 2 in g
    assert 99 in g
    assert 100 not in g
    assert len(g) == 98


def test_oversized_request_body_rejected(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    """Payloads above MAX_REQUEST_BYTES are rejected with 400 INVALID_FIELD."""
    monkeypatch.setenv("MAX_REQUEST_BYTES", "2048")
    big_payload = json.dumps({"session_id": "S-1", "pad": "x" * 3000}).encode("utf-8")
    resp = client.post(
        "/decide",
        content=big_payload,
        headers={"content-type": "application/json"},
    )
    assert resp.status_code == 400
    assert resp.json() == {"error": "INVALID_FIELD"}


def test_security_headers_and_disabled_docs(client: TestClient) -> None:
    """Responses include hardening headers and docs endpoints are disabled by default."""
    health = client.get("/health")
    assert health.status_code == 200
    assert health.headers["x-content-type-options"] == "nosniff"
    assert health.headers["x-frame-options"] == "DENY"
    assert health.headers["referrer-policy"] == "no-referrer"
    assert health.headers["cache-control"] == "no-store"

    assert client.get("/docs").status_code == 404
    assert client.get("/redoc").status_code == 404
    assert client.get("/openapi.json").status_code == 404


def test_cors_production_isolation_and_preflight(monkeypatch: pytest.MonkeyPatch) -> None:
    """Production CORS allows only explicit origins and never falls back to localhost."""
    import app.main as main_module

    try:
        monkeypatch.setenv("APP_ENV", "production")
        monkeypatch.delenv("CORS_ORIGINS", raising=False)
        importlib.reload(main_module)
        assert main_module.get_cors_origins() == []

        monkeypatch.setenv("CORS_ORIGINS", "https://nightwatch.example.com, * ")
        importlib.reload(main_module)
        assert main_module.get_cors_origins() == ["https://nightwatch.example.com"]

        prod_client = TestClient(main_module.app)
        preflight = prod_client.options(
            "/decide",
            headers={
                "Origin": "https://nightwatch.example.com",
                "Access-Control-Request-Method": "POST",
                "Access-Control-Request-Headers": "Content-Type",
            },
        )
        assert preflight.status_code == 200
        assert (
            preflight.headers.get("access-control-allow-origin")
            == "https://nightwatch.example.com"
        )
        assert preflight.headers.get("access-control-allow-credentials") is None

        disallowed = prod_client.options(
            "/decide",
            headers={
                "Origin": "http://localhost:3000",
                "Access-Control-Request-Method": "POST",
            },
        )
        assert disallowed.headers.get("access-control-allow-origin") is None
    finally:
        monkeypatch.delenv("APP_ENV", raising=False)
        monkeypatch.delenv("CORS_ORIGINS", raising=False)
        importlib.reload(main_module)


def test_session_store_evicts_ended_sessions_first() -> None:
    """SessionStore bounds memory by evicting ended sessions before active ones."""
    store = SessionStore(max_sessions=2)
    s1 = store.create("S-1")
    s1.ended = True
    s2 = store.create("S-2")
    s2.ended = False

    s3 = store.create("S-3")
    assert s3.session_id == "S-3"
    assert store.get("S-1") is None
    assert store.get("S-2") is not None


def test_no_dangerous_dynamic_execution_in_app() -> None:
    """Ensure app/ contains no eval/exec/os.system/subprocess calls."""
    app_dir = Path(__file__).resolve().parent.parent / "app"
    forbidden = ("eval(", "exec(", "os.system(", "subprocess.", "pickle.loads(")
    for py_file in app_dir.rglob("*.py"):
        content = py_file.read_text(encoding="utf-8")
        for token in forbidden:
            assert token not in content, f"Forbidden token {token!r} in {py_file}"


def test_health_monitor_records_failure_and_recovery(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """scripts/monitor_health.py logs failure counts and recovery events cleanly."""
    from scripts import monitor_health

    sequence = iter(
        [
            {
                "timestamp": "2026-12-10T00:00:00+00:00",
                "url": "https://example.invalid/health",
                "status": None,
                "response_time_ms": 12.3,
                "healthy": False,
                "error": "URLError: down",
            },
            {
                "timestamp": "2026-12-10T00:01:00+00:00",
                "url": "https://example.invalid/health",
                "status": 200,
                "response_time_ms": 8.4,
                "healthy": True,
                "error": None,
            },
        ]
    )

    def fake_check(url: str, timeout: float = 10.0) -> dict[str, object]:
        try:
            return next(sequence)
        except StopIteration:
            monitor_health._RUNNING = False
            return {
                "timestamp": "2026-12-10T00:02:00+00:00",
                "url": url,
                "status": 200,
                "response_time_ms": 5.0,
                "healthy": True,
                "error": None,
            }

    log_path = tmp_path / "health.jsonl"
    monkeypatch.setattr(monitor_health, "check_once", fake_check)
    monkeypatch.setattr(monitor_health, "_RUNNING", True)
    monkeypatch.setattr(monitor_health.time, "sleep", lambda _s: None)

    # Stop right after the 2nd record.
    orig_open = Path.open
    calls = {"n": 0}

    def stop_after_two(*args, **kwargs):
        calls["n"] += 1
        if calls["n"] >= 2:
            monitor_health._RUNNING = False
        return orig_open(*args, **kwargs)

    monkeypatch.setattr(Path, "open", stop_after_two)

    rc = monitor_health.run_monitor(
        url="https://example.invalid/health",
        interval=0.01,
        timeout=2.0,
        log_file=log_path,
        once=False,
    )
    assert rc == 0
    lines = [json.loads(line) for line in log_path.read_text(encoding="utf-8").splitlines()]
    assert len(lines) == 2
    assert lines[0]["event"] == "FAILURE"
    assert lines[0]["consecutive_failures"] == 1
    assert lines[1]["event"] == "RECOVERED"
    assert lines[1]["consecutive_failures"] == 0
    assert lines[1]["recovered_after_failures"] == 1

