"""
FastAPI Backend for Misinformation Detection System.

Phase 3: Database integration with Supabase.
All claims and evidence stored in database.

This module contains ONLY JSON API routes (no HTML/static serving).
Routes are grouped into APIRouters under backend/routers/ and included here.
The root main.py mounts this app at /api, so routes have no /api prefix.
"""

import os
import logging
import asyncio
from datetime import datetime
from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from starlette.middleware.gzip import GZipMiddleware
from fastapi.responses import JSONResponse
from dotenv import load_dotenv

# Load environment variables from .env file
load_dotenv()

# Configure logging
logging.basicConfig(
    level=os.getenv("LOG_LEVEL", "INFO"),
    format='ts=%(asctime)s level=%(levelname)s logger=%(name)s msg="%(message)s"',
    datefmt='%Y-%m-%d %H:%M:%S',
    encoding='utf-8',
)
logger = logging.getLogger(__name__)

# Initialize FastAPI app
app = FastAPI(
    title="Misinformation Detection API",
    description="API for detecting and fact-checking misinformation claims",
    version="2.0.0",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=[os.getenv("ALLOWED_ORIGIN", "*")],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)
app.add_middleware(GZipMiddleware, minimum_size=500)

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


# ---------------------------------------------------------------------------
# Application startup / shutdown
# ---------------------------------------------------------------------------
@app.on_event("startup")
async def startup_event():
    """Log application startup and warm the dashboard cache."""
    logger.info("=" * 80)
    logger.info("[FastAPI] Misinformation Detection API - STARTING")
    logger.info("[FastAPI] Phase 3: Database integration mode")
    logger.info(f"[FastAPI] Supabase URL: {os.getenv('SUPABASE_URL', 'NOT SET')}")
    logger.info("[FastAPI] Routers included: claims, dashboard, war_room, agents, health")
    logger.info("=" * 80)

    # Warm dashboard cache
    try:
        from backend.services.dashboard_loader import get_dashboard_claims_rotating
        loop = asyncio.get_event_loop()
        await loop.run_in_executor(
            None,
            lambda: get_dashboard_claims_rotating(
                n=15,
                ttl_seconds=int(os.getenv("DASHBOARD_TTL", "300")),
            ),
        )
        logger.info("[Startup] Dashboard cache warmed")
    except Exception as e:
        logger.warning(f"[Startup] Failed to warm dashboard cache: {e}")


@app.on_event("shutdown")
async def shutdown_event():
    """Log application shutdown."""
    logger.info("=" * 80)
    logger.info("[FastAPI] Misinformation Detection API - SHUTTING DOWN")
    logger.info("=" * 80)


if __name__ == "__main__":
    import uvicorn

    logger.info("[FastAPI] Starting server on http://0.0.0.0:8000")
    uvicorn.run(app, host="0.0.0.0", port=8000)
