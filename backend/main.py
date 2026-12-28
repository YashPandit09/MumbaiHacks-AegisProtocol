"""
FastAPI Backend for Misinformation Detection System.

Phase 3: Database integration with Supabase.
All claims and evidence stored in database.

This module contains ONLY JSON API routes (no HTML/static serving).
Routes are grouped into APIRouters under backend/routers/ and included here.
The root main.py mounts this app at /api, so routes have no /api prefix.
"""

import asyncio
from collections import OrderedDict, deque
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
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
RATE_LIMIT_WINDOW_SECONDS = 60.0
_MAX_RATE_LIMIT_KEYS = 10_000
_MUTATING_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})
_RATE_LIMIT_EXEMPT_PATHS = frozenset({"/healthz", "/readyz", "/api/healthz", "/api/readyz"})
_SIDE_EFFECT_POST_PATHS = frozenset(
    {
        "/claims/submit",
        "/explain-claim",
        "/deploy-response",
        "/trending/scan",
        "/scout/analyze",
        "/personal/scan",
        "/defense/generate",
        "/api/claims/submit",
        "/api/explain-claim",
        "/api/deploy-response",
        "/api/trending/scan",
        "/api/scout/analyze",
        "/api/personal/scan",
        "/api/defense/generate",
    }
)
_CLAIM_SUBMIT_PATHS = frozenset({"/claims/submit", "/api/claims/submit"})

_default_rate_buckets: OrderedDict[str, deque[float]] = OrderedDict()
_side_effect_rate_buckets: OrderedDict[str, deque[float]] = OrderedDict()
_daily_claim_counts: OrderedDict[str, tuple[str, int]] = OrderedDict()


def reset_rate_limiter() -> None:
    """Clear in-memory rate-limit and daily claim quota state (used by tests)."""
    _default_rate_buckets.clear()
    _side_effect_rate_buckets.clear()
    _daily_claim_counts.clear()


def _seconds_until_next_utc_midnight() -> int:
    now = datetime.now(timezone.utc)
    nxt = (now + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
    return max(1, int((nxt - now).total_seconds()) + 1)


def get_client_ip(request: Request, trusted_proxy_count: int = 0) -> str:
    """Resolve client IP from socket peer, trusting X-Forwarded-For only from right-hand hops."""
    peer_ip = request.client.host if request.client else "unknown"
    if trusted_proxy_count <= 0:
        return peer_ip
    xff = request.headers.get("x-forwarded-for", "")
    hops = [h.strip() for h in xff.split(",") if h.strip()]
    if len(hops) >= trusted_proxy_count:
        return hops[-trusted_proxy_count]
    return peer_ip


def _check_sliding_window(
    buckets: OrderedDict[str, deque[float]],
    key: str,
    limit: int,
    window_seconds: float,
    now: float,
) -> int:
    """Return 0 if allowed, else Retry-After seconds."""
    if limit <= 0:
        return 0
    cutoff = now - window_seconds
    if key not in buckets and len(buckets) >= _MAX_RATE_LIMIT_KEYS:
        stale = [k for k, ts in buckets.items() if not ts or ts[-1] <= cutoff]
        for k in stale:
            buckets.pop(k, None)
        while len(buckets) >= _MAX_RATE_LIMIT_KEYS:
            buckets.popitem(last=False)
    bucket = buckets.get(key)
    if bucket is None:
        bucket = deque()
        buckets[key] = bucket
    else:
        buckets.move_to_end(key)
    while bucket and bucket[0] <= cutoff:
        bucket.popleft()
    if len(bucket) >= limit:
        return max(1, int(window_seconds - (now - bucket[0])) + 1)
    bucket.append(now)
    return 0


def _check_daily_claim_quota(key: str, limit: int) -> int:
    """Return 0 if allowed, else Retry-After seconds until next UTC midnight."""
    if limit <= 0:
        return 0
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    if key not in _daily_claim_counts and len(_daily_claim_counts) >= _MAX_RATE_LIMIT_KEYS:
        stale = [k for k, (day, _) in _daily_claim_counts.items() if day != today]
        for k in stale:
            _daily_claim_counts.pop(k, None)
        while len(_daily_claim_counts) >= _MAX_RATE_LIMIT_KEYS:
            _daily_claim_counts.popitem(last=False)
    existing = _daily_claim_counts.get(key)
    count = existing[1] if (existing and existing[0] == today) else 0
    if count >= limit:
        return _seconds_until_next_utc_midnight()
    _daily_claim_counts[key] = (today, count + 1)
    _daily_claim_counts.move_to_end(key)
    return 0


# Create app at module level without reading settings at import time.
# docs_toggle_middleware enforces ENABLE_DOCS dynamically per request.
app = FastAPI(
    title="Misinformation Detection API",
    description="API for detecting and fact-checking misinformation claims",
    version="2.0.0",
)
app.add_middleware(GZipMiddleware, minimum_size=500)


def apply_log_levels(settings) -> None:
    """Suppress verbose HTTP client loggers when running in production."""
    if (settings.ENVIRONMENT or "").strip().lower() == "production":
        for name in ("httpx", "httpx2", "httpcore"):
            logging.getLogger(name).setLevel(logging.WARNING)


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
        apply_log_levels(settings)
        logging.basicConfig(
            level=settings.LOG_LEVEL,
            format="ts=%(asctime)s level=%(levelname)s logger=%(name)s "
            'rid=%(request_id)s msg="%(message)s"',
            datefmt="%Y-%m-%d %H:%M:%S",
            encoding="utf-8",
            filters=[RequestIdFilter()],
        )
        # Ensure every log record carries the request id, even for loggers
        # that do not propagate to the root handler.
        logging.getLogger().addFilter(RequestIdFilter())
        logger.info("[Aegis] Config: %s", settings.safe_summary())
        if (
            settings.ENVIRONMENT == "production"
            and not settings.DEMO_MODE
            and not settings.has_admin_key
        ):
            logger.warning(
                "[Aegis] ADMIN_API_KEY is not configured in production; admin-only routes will return HTTP 503."
            )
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
    app.state._dashboard_warm_task = asyncio.create_task(_warm_dashboard_cache())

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
    headers: dict[str, str] = {}
    retry_after = getattr(exc, "retry_after", None)
    if retry_after is not None:
        headers["Retry-After"] = str(max(1, int(retry_after)))
    return JSONResponse(
        status_code=exc.status_code,
        headers=headers,
        content={"detail": {"error": exc.message, "code": exc.error_code}},
    )


# ---------------------------------------------------------------------------
# Request size limit, rate limiting, and logging middleware
# ---------------------------------------------------------------------------


_DOC_PATHS = frozenset(
    {"/docs", "/openapi.json", "/redoc", "/api/docs", "/api/openapi.json", "/api/redoc"}
)


@app.middleware("http")
async def docs_toggle_middleware(request: Request, call_next):
    """Hide API docs and OpenAPI schema when ENABLE_DOCS is false."""
    if request.url.path in _DOC_PATHS and not get_settings().ENABLE_DOCS:
        return JSONResponse(status_code=404, content={"detail": "Not Found"})
    return await call_next(request)


@app.middleware("http")
async def request_size_limit_middleware(request: Request, call_next):
    """Reject oversized mutating API request bodies (413) and non-JSON POST bodies (415)."""
    if request.method in _MUTATING_METHODS:
        max_bytes = get_settings().MAX_BODY_BYTES
        cl = request.headers.get("content-length")
        if cl is not None:
            try:
                if int(cl) > max_bytes:
                    return JSONResponse(
                        status_code=413,
                        content={
                            "detail": {
                                "error": f"Request body exceeds {max_bytes} bytes",
                                "code": "payload_too_large",
                            }
                        },
                    )
            except ValueError:
                pass
        body = await request.body()
        if len(body) > max_bytes:
            return JSONResponse(
                status_code=413,
                content={
                    "detail": {
                        "error": f"Request body exceeds {max_bytes} bytes",
                        "code": "payload_too_large",
                    }
                },
            )
        if request.method == "POST":
            ct = (request.headers.get("content-type") or "").split(";", 1)[0].strip().lower()
            if (body or ct) and ct != "application/json":
                return JSONResponse(
                    status_code=415,
                    content={
                        "detail": {
                            "error": "Content-Type must be application/json.",
                            "code": "unsupported_media_type",
                        }
                    },
                )
    return await call_next(request)


@app.middleware("http")
async def rate_limit_middleware(request: Request, call_next):
    """Per-IP sliding-window rate limits (default + side-effect POST) and daily claim quota."""
    path = request.url.path
    if path not in _RATE_LIMIT_EXEMPT_PATHS:
        settings = get_settings()
        client_ip = get_client_ip(request, settings.TRUSTED_PROXY_COUNT)
        now = time.monotonic()

        retry_after = _check_sliding_window(
            _default_rate_buckets,
            client_ip,
            settings.RATE_LIMIT_DEFAULT,
            RATE_LIMIT_WINDOW_SECONDS,
            now,
        )
        if retry_after > 0:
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

        if request.method == "POST" and path in _SIDE_EFFECT_POST_PATHS:
            retry_after = _check_sliding_window(
                _side_effect_rate_buckets,
                client_ip,
                settings.RATE_LIMIT_SIDE_EFFECT,
                RATE_LIMIT_WINDOW_SECONDS,
                now,
            )
            if retry_after > 0:
                return JSONResponse(
                    status_code=429,
                    headers={"Retry-After": str(retry_after)},
                    content={
                        "detail": {
                            "error": "Side-effect rate limit exceeded; please retry shortly.",
                            "code": "rate_limited",
                        }
                    },
                )

        if request.method == "POST" and path in _CLAIM_SUBMIT_PATHS:
            retry_after = _check_daily_claim_quota(
                client_ip,
                settings.MAX_CLAIMS_PER_IP_PER_DAY,
            )
            if retry_after > 0:
                return JSONResponse(
                    status_code=429,
                    headers={"Retry-After": str(retry_after)},
                    content={
                        "detail": {
                            "error": "Daily claim submission quota exceeded.",
                            "code": "rate_limited",
                        }
                    },
                )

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
