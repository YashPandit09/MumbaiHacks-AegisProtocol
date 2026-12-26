"""
FastAPI Backend for Misinformation Detection System.

Phase 3: Database integration with Supabase.
All claims and evidence stored in database.

This module contains ONLY JSON API routes (no HTML/static serving).
Routes are grouped into APIRouters under backend/routers/ and included here.
The root main.py mounts this app at /api, so routes have no /api prefix.
"""

import asyncio
from collections import defaultdict, deque
from contextlib import asynccontextmanager
import logging
import time
import uuid

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from starlette.middleware.gzip import GZipMiddleware

from backend.config import (
    get_settings,
    set_request_id,
    reset_request_id,
    RequestIdFilter,
)
from backend.log_redaction import install_redaction
from backend.services.llm_client import LLMError

# --- App startup config (read lazily via get_settings() in lifespan) ---
logger = logging.getLogger(__name__)

# --- Security limits (enforced on API routes) ---
MAX_REQUEST_BODY_BYTES = 1_048_576  # 1 MiB
RATE_LIMIT_REQUESTS = 120
RATE_LIMIT_WINDOW_SECONDS = 60.0
_MUTATING_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})
_RATE_LIMIT_EXEMPT_PATHS = frozenset({"/healthz", "/readyz", "/api/healthz", "/api/readyz"})
_rate_limit_buckets: dict[str, deque[float]] = defaultdict(deque)


def reset_rate_limiter() -> None:
    """Clear in-memory rate-limit state (used by tests)."""
    _rate_limit_buckets.clear()


# Create app at module level
app = FastAPI(
    title="Misinformation Detection API",
    description="API for detecting and fact-checking misinformation claims",
    version="2.0.0",
)
app.add_middleware(GZipMiddleware, minimum_size=500)


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Application lifespan: startup + shutdown.

    Startup:
      - Logs a safe (secret-free) configuration summary.
      - Warms the dashboard cache in a background task with a short timeout.
        Failure here must NOT crash startup.
    """
    # --- Startup ---
    logger.info("=" * 60)
    logger.info("[Aegis] Application starting")

    # Safe config summary (no secrets) - read settings at call time
    try:
        settings = get_settings()
        install_redaction(settings)
        logging.basicConfig(
            level=settings.LOG_LEVEL,
            format='ts=%(asctime)s level=%(levelname)s logger=%(name)s '
                   'rid=%(request_id)s msg="%(message)s"',
            datefmt='%Y-%m-%d %H:%M:%S',
            encoding='utf-8',
            filters=[RequestIdFilter()],
        )
        # Ensure every log record carries the request id, even for loggers
        # that do not propagate to the root handler.
        logging.getLogger().addFilter(RequestIdFilter())
        logger.info("[Aegis] Config: %s", settings.safe_summary())
    except Exception as e:
        logger.warning("[Aegis] Could not load config summary: %s", e)

    # Warm dashboard cache in background (non-blocking, safe to fail)
    async def _warm_dashboard_cache():
        try:
            from backend.services.dashboard_loader import get_dashboard_claims_rotating
            loop = asyncio.get_event_loop()
            await asyncio.wait_for(
                loop.run_in_executor(
                    None,
                    lambda: get_dashboard_claims_rotating(
                        n=15,
                        ttl_seconds=300,
                    ),
                ),
                timeout=5.0,
            )
            logger.info("[Aegis] Dashboard cache warmed")
        except asyncio.TimeoutError:
            logger.warning("[Aegis] Dashboard cache warm-up timed out (non-fatal)")
        except Exception as e:
            logger.warning("[Aegis] Dashboard cache warm-up failed (non-fatal): %s", e)

    # Schedule dashboard cache warm-up in the background
    app.state._dashboard_warm_task = asyncio.create_task(
        _warm_dashboard_cache()
    )

    logger.info("=" * 60)

    yield

    # --- Shutdown ---
    logger.info("=" * 60)
    logger.info("[Aegis] Application shutting down")
    logger.info("=" * 60)

# ---------------------------------------------------------------------------
# API Routers (mounted under /api by root main.py; no /api prefix here)
# ---------------------------------------------------------------------------
from backend.routers import claims as claims_router  # noqa: E402
from backend.routers import dashboard as dashboard_router  # noqa: E402
from backend.routers import war_room as war_room_router  # noqa: E402
from backend.routers import agents as agents_router  # noqa: E402
from backend.routers import health as health_router  # noqa: E402

app.include_router(claims_router.router)
app.include_router(dashboard_router.router)
app.include_router(war_room_router.router)
app.include_router(agents_router.router)
app.include_router(health_router.router)


@app.exception_handler(LLMError)
async def llm_error_handler(request: Request, exc: LLMError):
    """Map typed LLM errors (503/429/504/502) to structured HTTP responses."""
    return JSONResponse(
        status_code=exc.status_code,
        content={"detail": {"error": exc.message, "code": exc.error_code}},
    )


# ---------------------------------------------------------------------------
# Request size limit, rate limiting, and logging middleware
# ---------------------------------------------------------------------------


@app.middleware("http")
async def request_size_limit_middleware(request: Request, call_next):
    """Reject oversized mutating API request bodies with HTTP 413."""
    if request.method in _MUTATING_METHODS:
        cl = request.headers.get("content-length")
        if cl is not None:
            try:
                if int(cl) > MAX_REQUEST_BODY_BYTES:
                    return JSONResponse(
                        status_code=413,
                        content={
                            "detail": {
                                "error": f"Request body exceeds {MAX_REQUEST_BODY_BYTES} bytes",
                                "code": "payload_too_large",
                            }
                        },
                    )
            except ValueError:
                pass
        body = await request.body()
        if len(body) > MAX_REQUEST_BODY_BYTES:
            return JSONResponse(
                status_code=413,
                content={
                    "detail": {
                        "error": f"Request body exceeds {MAX_REQUEST_BODY_BYTES} bytes",
                        "code": "payload_too_large",
                    }
                },
            )
    return await call_next(request)


@app.middleware("http")
async def rate_limit_middleware(request: Request, call_next):
    """Per-IP sliding-window rate limit for mutating API routes."""
    if (
        request.method in _MUTATING_METHODS
        and request.url.path not in _RATE_LIMIT_EXEMPT_PATHS
    ):
        now = time.monotonic()
        cutoff = now - RATE_LIMIT_WINDOW_SECONDS
        client_ip = request.client.host if request.client else "unknown"
        if len(_rate_limit_buckets) > 10_000 and client_ip not in _rate_limit_buckets:
            stale = [ip for ip, ts in _rate_limit_buckets.items() if not ts or ts[-1] <= cutoff]
            for ip in stale:
                _rate_limit_buckets.pop(ip, None)
        bucket = _rate_limit_buckets[client_ip]
        while bucket and bucket[0] <= cutoff:
            bucket.popleft()
        if len(bucket) >= RATE_LIMIT_REQUESTS:
            retry_after = max(1, int(RATE_LIMIT_WINDOW_SECONDS - (now - bucket[0])) + 1)
            return JSONResponse(
                status_code=429,
                headers={"Retry-After": str(retry_after)},
                content={
                    "detail": {
                        "error": "Too many requests; please retry shortly.",
                        "code": "rate_limited",
                    }
                },
            )
        bucket.append(now)
    return await call_next(request)


@app.middleware("http")
async def request_logger(request: Request, call_next):
    rid = request.headers.get("X-Request-ID") or str(uuid.uuid4())
    set_request_id(rid)
    start = time.perf_counter()
    try:
        response = await call_next(request)
    finally:
        reset_request_id()
    duration = (time.perf_counter() - start) * 1000.0
    logger.info(
        "rid=%s method=%s path=%s status=%s duration_ms=%.1f",
        rid,
        request.method,
        request.url.path,
        response.status_code,
        duration,
    )
    response.headers["X-Request-ID"] = rid
    return response


if __name__ == "__main__":
    import uvicorn

    logger.info("[FastAPI] Starting server on http://0.0.0.0:8000")
    uvicorn.run(app, host="0.0.0.0", port=8000)
