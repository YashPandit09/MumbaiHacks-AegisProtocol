"""Health API routes.

Endpoints (mounted under /api, no /api prefix here):
- GET /healthz  (trivial liveness check)
- GET /readyz   (readiness check with dependency status)
"""

import logging
from fastapi import APIRouter
from fastapi.responses import JSONResponse

from backend.config import get_settings

settings = get_settings()
logger = logging.getLogger(__name__)

router = APIRouter(tags=["health"])


@router.get("/healthz")
async def healthz():
    """Trivial liveness check — always returns ok if the process is alive."""
    return {"status": "ok"}


@router.get("/readyz")
async def readyz():
    """Readiness check — reports dependency configuration status.

    Returns 200 if the core path (db or in-memory fallback + llm or demo
    mode) can work, else 503. Presence checks only — no network calls, no
    secrets in the response.
    """
    deps = {
        "llm": "configured" if settings.has_llm else "missing",
        "llm_base_url": settings.LLM_BASE_URL if settings.has_llm else None,
        "supabase": "configured" if settings.has_supabase else "missing",
        "tavily": "configured" if settings.has_tavily else "missing",
        "search_provider": settings.effective_search_provider,
        "apify": "configured" if settings.has_apify else "missing",
        "admin_api_key": "configured" if settings.has_admin_key else "missing",
    }

    # Core path is healthy if we have LLM or DEMO_MODE
    core_ok = settings.has_llm or settings.DEMO_MODE
    status = "ok" if core_ok else "degraded"
    http_status = 200 if core_ok else 503

    return JSONResponse(
        status_code=http_status,
        content={
            "status": status,
            "environment": settings.ENVIRONMENT,
            "demo_mode": settings.DEMO_MODE,
            "dependencies": deps,
        },
    )
