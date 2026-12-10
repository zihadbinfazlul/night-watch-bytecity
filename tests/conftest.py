"""Pytest configuration for the NIGHT WATCH test suite.

It puts the project root and the tests directory on `sys.path` so the
audit helpers can be imported, and exposes the `client` fixture to every
test module.
"""

from __future__ import annotations

import os
import sys

TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
PROJECT_ROOT = os.path.dirname(TESTS_DIR)

for path in (PROJECT_ROOT, TESTS_DIR):
    if path not in sys.path:
        sys.path.insert(0, path)

from audit_helpers import client  # noqa: E402,F401  (re-exported fixture)


# ---------------------------------------------------------------------------
# STEP 4: a real HTTP server for the performance and concurrency tests
# ---------------------------------------------------------------------------


import contextlib  # noqa: E402
import socket  # noqa: E402
import threading  # noqa: E402
import time  # noqa: E402
from typing import Iterator  # noqa: E402

import httpx  # noqa: E402
import pytest  # noqa: E402
import uvicorn  # noqa: E402


def _free_port() -> int:
    """Ask the OS for a port nobody is using."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


class LiveServer:
    """A uvicorn server running the real application on a real socket."""

    def __init__(self) -> None:
        self.port = _free_port()
        self.base_url = f"http://127.0.0.1:{self.port}"
        self._config = uvicorn.Config(
            "app.main:app",
            host="127.0.0.1",
            port=self.port,
            log_level="warning",
            lifespan="on",
        )
        self._server = uvicorn.Server(self._config)
        self._thread: threading.Thread | None = None

    def start(self, timeout: float = 30.0) -> "LiveServer":
        self._thread = threading.Thread(
            target=self._server.run, name="perf-uvicorn", daemon=True
        )
        self._thread.start()
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if getattr(self._server, "started", False):
                return self
            time.sleep(0.02)
        raise RuntimeError("the live server did not start in time")

    def stop(self) -> None:
        self._server.should_exit = True
        if self._thread is not None:
            self._thread.join(timeout=15.0)

    def reset(self) -> None:
        """Drop every session, so one test cannot see another's night."""
        import app.main as main_module

        with contextlib.suppress(Exception):
            main_module.store = type(main_module.store)()
            main_module.orchestrator = type(main_module.orchestrator)(main_module.store)


@pytest.fixture(scope="module")
def live_server() -> Iterator[LiveServer]:
    """A uvicorn server for the whole performance module."""
    server = LiveServer()
    server.start()
    try:
        yield server
    finally:
        server.stop()


@pytest.fixture()
def clean_server(live_server: LiveServer) -> LiveServer:
    """The live server with an empty session store."""
    live_server.reset()
    yield live_server
    live_server.reset()


@pytest.fixture()
def http(live_server: LiveServer) -> Iterator[httpx.Client]:
    """A client pointed at the live server."""
    with httpx.Client(base_url=live_server.base_url, timeout=30.0) as client:
        yield client
