"""
FastAPI Backend for Misinformation Detection System.

Phase 3: Database integration with Supabase.
All claims and evidence stored in database.

This module contains ONLY JSON API routes (no HTML/static serving).
Routes are grouped into APIRouters under backend/routers/ and included here.
The root main.py mounts this app at /api, so routes have no /api prefix.
"""

import logging
from contextlib import asynccontextmanager
from datetime import datetime
from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from starlette.middleware.gzip import GZipMiddleware
from fastapi.responses import JSONResponse

from backend.config import get_settings
from backend.log_redaction import install_redaction
from backend.services.llm_client import LLMError

# --- App startup config (read lazily via get_settings() in lifespan) ---
logger = logging.getLogger(__name__)

# Create app at module level; middleware configured lazily below
app = FastAPI(
    title="Misinformation Detection API",
    description="API for detecting and fact-checking misinformation claims",
    version="2.0.0",
)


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
            format='ts=%(asctime)s level=%(levelname)s logger=%(name)s msg="%(message)s"',
            datefmt='%Y-%m-%d %H:%M:%S',
            encoding='utf-8',
        )
        logger.info("[Aegis] Config: %s", settings.safe_summary())

        # Configure CORS from settings
        app.add_middleware(
            CORSMiddleware,
            allow_origins=settings.allowed_origins_list,
            allow_credentials=True,
            allow_methods=["*"],
            allow_headers=["*"],
        )
        app.add_middleware(GZipMiddleware, minimum_size=500)
    except Exception as e:
        logger.warning("[Aegis] Could not load config summary: %s", e)
        # Fallback middleware
        app.add_middleware(
            CORSMiddleware,
            allow_origins=["*"],
            allow_credentials=True,
            allow_methods=["*"],
            allow_headers=["*"],
        )
        app.add_middleware(GZipMiddleware, minimum_size=500)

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

    asyncio.create_task(_warm_dashboard_cache())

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
# Request logging middleware
# ---------------------------------------------------------------------------
import time  # noqa: E402
import uuid  # noqa: E402

@app.middleware("http")
async def request_logger(request: Request, call_next):
    rid = request.headers.get("X-Request-ID") or str(uuid.uuid4())
    start = time.perf_counter()
    response = await call_next(request)
    duration = (time.perf_counter() - start) * 1000.0
    logger.info(
        f"[HTTP] rid={rid} method={request.method} path={request.url.path} "
        f"status={response.status_code} duration_ms={duration:.1f}"
    )
    response.headers["X-Request-ID"] = rid
    return response


if __name__ == "__main__":
    import uvicorn

    logger.info("[FastAPI] Starting server on http://0.0.0.0:8000")
    uvicorn.run(app, host="0.0.0.0", port=8000)
