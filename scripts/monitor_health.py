"""Continuous availability monitor for NIGHT WATCH.

Polls <BACKEND_URL>/health at a fixed interval and records:
  - Timestamp (UTC ISO-8601)
  - HTTP status
  - Response time (ms)
  - Connection / timeout failures
  - Consecutive failed checks
  - Recovery events after failures

Usage:
  python scripts/monitor_health.py --url https://YOUR-BACKEND-DOMAIN/health --interval 60 --log-file logs/uptime.jsonl
  python scripts/monitor_health.py --url http://127.0.0.1:8000/health --once
"""

from __future__ import annotations

import argparse
import json
import os
import signal
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

_RUNNING = True


def _handle_signal(_signum: int, _frame: object) -> None:
    global _RUNNING
    _RUNNING = False


def check_once(url: str, timeout: float = 10.0) -> dict[str, object]:
    """Perform a single GET health check and return structured metrics."""
    started = time.perf_counter()
    timestamp = datetime.now(timezone.utc).isoformat()
    req = urllib.request.Request(
        url,
        method="GET",
        headers={"Accept": "application/json", "User-Agent": "night-watch-monitor/1.0"},
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            elapsed_ms = round((time.perf_counter() - started) * 1000.0, 2)
            healthy = resp.status == 200
            try:
                parsed = json.loads(raw)
                if parsed.get("status") != "ok":
                    healthy = False
            except Exception:
                healthy = False
            return {
                "timestamp": timestamp,
                "url": url,
                "status": resp.status,
                "response_time_ms": elapsed_ms,
                "healthy": healthy,
                "error": None if healthy else "unexpected_health_payload",
            }
    except urllib.error.HTTPError as exc:
        elapsed_ms = round((time.perf_counter() - started) * 1000.0, 2)
        return {
            "timestamp": timestamp,
            "url": url,
            "status": exc.code,
            "response_time_ms": elapsed_ms,
            "healthy": False,
            "error": f"http_error_{exc.code}",
        }
    except Exception as exc:
        elapsed_ms = round((time.perf_counter() - started) * 1000.0, 2)
        return {
            "timestamp": timestamp,
            "url": url,
            "status": None,
            "response_time_ms": elapsed_ms,
            "healthy": False,
            "error": f"{type(exc).__name__}: {exc}",
        }


def run_monitor(
    url: str,
    interval: float,
    timeout: float,
    log_file: Optional[Path],
    once: bool,
) -> int:
    consecutive_failures = 0
    had_outage = False

    if log_file is not None:
        log_file.parent.mkdir(parents=True, exist_ok=True)

    while _RUNNING:
        record = check_once(url, timeout=timeout)
        if record["healthy"]:
            recovered_from = consecutive_failures if had_outage else 0
            consecutive_failures = 0
            had_outage = False
            record["consecutive_failures"] = 0
            record["event"] = "RECOVERED" if recovered_from > 0 else "OK"
            if recovered_from > 0:
                record["recovered_after_failures"] = recovered_from
        else:
            consecutive_failures += 1
            had_outage = True
            record["consecutive_failures"] = consecutive_failures
            record["event"] = "FAILURE"

        line = json.dumps(record, ensure_ascii=False)
        print(line, flush=True)
        if log_file is not None:
            with log_file.open("a", encoding="utf-8") as fh:
                fh.write(line + "\n")

        if once:
            return 0 if record["healthy"] else 1

        slept = 0.0
        while _RUNNING and slept < interval:
            step = min(0.5, interval - slept)
            time.sleep(step)
            slept += step

    return 0


def main() -> int:
    signal.signal(signal.SIGINT, _handle_signal)
    signal.signal(signal.SIGTERM, _handle_signal)

    parser = argparse.ArgumentParser(description="NIGHT WATCH /health uptime monitor")
    parser.add_argument(
        "--url",
        default=os.getenv("NIGHT_WATCH_HEALTH_URL", ""),
        help="Full health endpoint URL (e.g. https://your-app.up.railway.app/health)",
    )
    parser.add_argument(
        "--interval",
        type=float,
        default=60.0,
        help="Seconds between health checks (default: 60)",
    )
    parser.add_argument(
        "--timeout",
        type=float,
        default=10.0,
        help="HTTP request timeout in seconds (default: 10)",
    )
    parser.add_argument(
        "--log-file",
        default="logs/health_monitor.jsonl",
        help="Path to append JSONL records",
    )
    parser.add_argument(
        "--no-log",
        action="store_true",
        help="Disable writing JSONL records to disk",
    )
    parser.add_argument(
        "--once",
        action="store_true",
        help="Run a single check and exit (0 if healthy, 1 otherwise)",
    )
    args = parser.parse_args()

    url = args.url.strip()
    if not url:
        print("Error: provide --url or set NIGHT_WATCH_HEALTH_URL.", file=sys.stderr)
        return 2
    if not url.endswith("/health"):
        url = url.rstrip("/") + "/health"

    log_path = (
        None
        if args.no_log or not args.log_file.strip() or args.log_file.strip().lower() == "none"
        else Path(args.log_file)
    )
    return run_monitor(
        url=url,
        interval=max(1.0, args.interval),
        timeout=max(1.0, args.timeout),
        log_file=log_path,
        once=args.once,
    )


if __name__ == "__main__":
    raise SystemExit(main())

