"""Health API routes.

Endpoints (mounted under /api, no /api prefix here):
- GET /healthz  (trivial liveness check)
- GET /readyz   (readiness check with dependency status)
"""

import logging
from fastapi import APIRouter
from fastapi.responses import JSONResponse

from backend.config import get_settings
from backend.services.llm_client import get_daily_budget_status, get_rate_limit_status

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
        "llm": "configured" if get_settings().has_llm else "missing",
        "llm_base_url": get_settings().LLM_BASE_URL if get_settings().has_llm else None,
        "supabase": "configured" if get_settings().has_supabase else "missing",
        "tavily": "configured" if get_settings().has_tavily else "missing",
        "search_provider": get_settings().effective_search_provider,
        "apify": "configured" if get_settings().has_apify else "missing",
        "admin_api_key": "configured" if get_settings().has_admin_key else "missing",
        "twilio": "configured" if get_settings().has_twilio else "missing",
        "llm_daily_budget": get_daily_budget_status(),
        "llm_rate_limits": get_rate_limit_status(),
    }

    # Core path is healthy if we have LLM or DEMO_MODE
    settings = get_settings()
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
