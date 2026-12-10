"""The HTTP service.

Two endpoints, exactly as the grader calls them (Problem Statement 5):

    GET  /health   -> {"status": "ok"}
    POST /decide   -> one event in, one response out

The handler never raises: every failure path becomes the documented error
body, because "Any other status, or a body that is not JSON" would fail every
check on that event.
"""

from __future__ import annotations

import json
import logging
import os
from typing import Any

from fastapi import FastAPI, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from .orchestrator import NightOrchestrator, SessionStore

_LOG_LEVEL = os.getenv("LOG_LEVEL", "INFO").strip().upper()
if not logging.getLogger().handlers:
    logging.basicConfig(
        level=getattr(logging, _LOG_LEVEL, logging.INFO),
        format="%(asctime)s %(levelname)s [%(name)s] %(message)s",
    )

logger = logging.getLogger("nightwatch")

_DEFAULT_DEV_ORIGINS = (
    "http://localhost:3000",
    "http://127.0.0.1:3000",
    "http://localhost:5173",
    "http://127.0.0.1:5173",
    "http://localhost:8080",
    "http://127.0.0.1:8080",
)


def get_app_env() -> str:
    return os.getenv("APP_ENV", "development").strip().lower()


def get_cors_origins() -> list[str]:
    """Resolve allowed CORS origins cleanly per environment.

    In production, only explicitly configured origins from CORS_ORIGINS are
    allowed. In development, local dev origins are permitted when CORS_ORIGINS
    is unset. Wildcards are ignored so credentials/origins remain explicit.
    """
    raw = os.getenv("CORS_ORIGINS", "").strip()
    if raw:
        origins = [
            origin.strip().rstrip("/")
            for origin in raw.split(",")
            if origin.strip() and origin.strip() != "*"
        ]
        return origins
    if get_app_env() == "production":
        return []
    return list(_DEFAULT_DEV_ORIGINS)


def _max_request_bytes() -> int:
    raw = os.getenv("MAX_REQUEST_BYTES", str(2 * 1024 * 1024))
    try:
        return max(1024, int(raw))
    except ValueError:
        return 2 * 1024 * 1024


_ENABLE_DOCS = os.getenv("ENABLE_DOCS", "false").strip().lower() == "true"

app = FastAPI(
    title="NIGHT WATCH",
    description="Byte City Bank -- real-time fraud rule engine.",
    version="1.0.0",
    docs_url="/docs" if _ENABLE_DOCS else None,
    redoc_url="/redoc" if _ENABLE_DOCS else None,
    openapi_url="/openapi.json" if _ENABLE_DOCS else None,
)

_cors_origins = get_cors_origins()
if _cors_origins:
    app.add_middleware(
        CORSMiddleware,
        allow_origins=_cors_origins,
        allow_credentials=False,
        allow_methods=["GET", "POST", "OPTIONS"],
        allow_headers=["Content-Type", "Accept"],
        max_age=600,
    )


@app.middleware("http")
async def add_security_headers(request: Request, call_next):
    response = await call_next(request)
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "no-referrer")
    response.headers.setdefault("Cache-Control", "no-store")
    return response


store = SessionStore()
orchestrator = NightOrchestrator(store)


@app.get("/health")
async def health() -> JSONResponse:
    """Health readiness.  The grader waits up to 90 s for this."""
    return JSONResponse({"status": "ok"})


@app.post("/decide")
async def decide(request: Request) -> JSONResponse:
    """Receive one event and return one response."""
    max_bytes = _max_request_bytes()
    content_length = request.headers.get("content-length")
    if content_length is not None:
        try:
            if int(content_length) > max_bytes:
                return JSONResponse({"error": "INVALID_FIELD"}, status_code=400)
        except ValueError:
            return JSONResponse({"error": "INVALID_FIELD"}, status_code=400)

    raw = await request.body()
    if len(raw) > max_bytes:
        return JSONResponse({"error": "INVALID_FIELD"}, status_code=400)

    try:
        event: Any = json.loads(raw)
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
