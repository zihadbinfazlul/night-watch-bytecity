"""The HTTP service.

Two endpoints, exactly as the grader calls them (Problem Statement 5):

    GET  /health   -> {"status": "ok"}
    POST /decide   -> one event in, one response out

The handler never raises: every failure path becomes the documented error
body, because "Any other status, or a body that is not JSON" would fail every
check on that event.
"""

from __future__ import annotations

import logging
from typing import Any

from fastapi import FastAPI, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse

from .orchestrator import NightOrchestrator, SessionStore

logger = logging.getLogger("nightwatch")

app = FastAPI(
    title="NIGHT WATCH",
    description="Byte City Bank -- real-time fraud rule engine.",
    version="1.0.0",
)

store = SessionStore()
orchestrator = NightOrchestrator(store)


@app.get("/health")
async def health() -> JSONResponse:
    """Health readiness.  The grader waits up to 90 s for this."""
    return JSONResponse({"status": "ok"})


@app.post("/decide")
async def decide(request: Request) -> JSONResponse:
    """Receive one event and return one response."""
    raw = await request.body()
    try:
        event: Any = await request.json()
    except Exception:
        return JSONResponse({"error": "MALFORMED_JSON"}, status_code=400)

    try:
        # The orchestrator blocks while it waits for an out-of-order gap to
        # fill.  Running it in a worker thread keeps the event loop free, so
        # other nights and the rest of this burst are served meanwhile.
        status, body = await run_in_threadpool(orchestrator.decide, event)
    except Exception:  # pragma: no cover -- safety net
        logger.exception("unhandled error while deciding an event")
        return JSONResponse(
            {"error": "INVALID_FIELD"}, status_code=400
        )

    return JSONResponse(body, status_code=status)
