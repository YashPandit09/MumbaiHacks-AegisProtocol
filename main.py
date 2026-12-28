"""Aegis Protocol root application.

Serves the frontend (HTML pages, CSS, JS, images) and mounts the backend
JSON API at /api. Page routes live ONLY here; backend/main.py contains
API routes only (no HTML/static serving).
"""

import asyncio
import logging
import os
import uuid
from contextlib import asynccontextmanager
from fastapi import FastAPI
from fastapi.responses import FileResponse
from starlette.middleware.cors import CORSMiddleware as StarletteCORSMiddleware
from starlette.middleware.trustedhost import TrustedHostMiddleware
from fastapi.staticfiles import StaticFiles
from backend.main import app as backend_app
from backend.config import get_settings, set_request_id, reset_request_id

logger = logging.getLogger(__name__)

# Strict Content Security Policy:
# - script-src allows 'self' + exact Chart.js CDN origin (no 'unsafe-inline').
# - style-src includes 'unsafe-inline' because existing HTML templates use
#   inline <style> blocks (4 pages) and style="" attributes (all 10 pages).
CONTENT_SECURITY_POLICY = (
    "default-src 'self'; "
    "script-src 'self' https://cdn.jsdelivr.net; "
    "style-src 'self' 'unsafe-inline'; "
    "img-src 'self' data:; "
    "connect-src 'self'; "
    "frame-ancestors 'none'; "
    "base-uri 'none'; "
    "form-action 'self'"
)
PERMISSIONS_POLICY = "camera=(), microphone=(), geolocation=(), payment=()"


def _get_allowed_origins() -> list[str]:
    """Read ALLOWED_ORIGINS from env, return parsed list."""
    raw = os.environ.get("ALLOWED_ORIGINS", "http://localhost:8000")
    return [o.strip() for o in raw.split(",") if o.strip()]


def _validate_cors_production() -> None:
    """Refuse to start in production if ALLOWED_ORIGINS contains '*'.

    Starlette's CORSMiddleware does not validate origins at startup, so this
    check provides the production wildcard refusal that the built-in cannot.
    """
    if os.environ.get("ENVIRONMENT", "development") == "production":
        if "*" in _get_allowed_origins():
            raise RuntimeError(
                "CORS allow_origins contains '*' in production — refuse to start. "
                "Set ALLOWED_ORIGINS to specific origins."
            )


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Application lifespan: startup + shutdown.

    Startup:
      - Logs a safe (secret-free) configuration summary.
      - Warms the dashboard cache in a background task.
    """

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

    app.state._dashboard_warm_task = asyncio.create_task(_warm_dashboard_cache())

    logger.info("=" * 60)
    logger.info("[Aegis] Application starting")
    settings = get_settings()
    if (
        settings.ENVIRONMENT == "production"
        and not settings.DEMO_MODE
        and not settings.has_admin_key
    ):
        logger.warning(
            "[Aegis] ADMIN_API_KEY is not configured in production; admin-only routes will return HTTP 503."
        )
    yield

    logger.info("=" * 60)
    logger.info("[Aegis] Application shutting down")
    logger.info("=" * 60)


app = FastAPI(lifespan=lifespan)

# Validate production CORS configuration before adding middleware.
# Starlette's CORSMiddleware does not refuse '*' in production, so we check here.
_validate_cors_production()

# Add Starlette's built-in CORSMiddleware (same effective config as the
# previous custom middleware, minus the per-request env re-read;
# tests reload the module so env changes are picked up on each TestClient).
app.add_middleware(
    StarletteCORSMiddleware,
    allow_origins=_get_allowed_origins(),
    allow_credentials=False,
    allow_methods=["GET", "POST", "OPTIONS"],
    allow_headers=["Content-Type", "Authorization", "X-API-Key", "X-Request-ID"],
    max_age=600,
)
app.add_middleware(
    TrustedHostMiddleware,
    allowed_hosts=get_settings().allowed_hosts_list,
)


@app.middleware("http")
async def request_id_middleware(request, call_next):
    """Attach a request id and defensive security headers on every response."""
    rid = request.headers.get("X-Request-ID") or str(uuid.uuid4())
    set_request_id(rid)
    try:
        response = await call_next(request)
    finally:
        reset_request_id()
    response.headers["X-Request-ID"] = rid
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    response.headers.setdefault("Permissions-Policy", PERMISSIONS_POLICY)
    response.headers.setdefault("Cross-Origin-Opener-Policy", "same-origin")
    response.headers.setdefault("Content-Security-Policy", CONTENT_SECURITY_POLICY)
    if get_settings().ENVIRONMENT == "production":
        response.headers.setdefault(
            "Strict-Transport-Security", "max-age=31536000; includeSubDomains"
        )
    return response


# Mount backend JSON API at /api
app.mount("/api", backend_app)

# Mount static assets (CSS, JS, images) at /static
app.mount("/static", StaticFiles(directory="frontend"), name="static")


# Serve key CSS/JS at root paths (referenced by frontend HTML)
@app.get("/dashboard.css")
def serve_dashboard_css():
    return FileResponse("frontend/dashboard.css")


@app.get("/dashboard.js")
def serve_dashboard_js():
    return FileResponse("frontend/dashboard.js")


# ---------------------------------------------------------------------------
# Frontend page routes (live ONLY here)
# ---------------------------------------------------------------------------


@app.get("/")
def index():
    return FileResponse("frontend/index.html")


@app.get("/dashboard")
def dashboard_page():
    return FileResponse("frontend/dashboard.html")


@app.get("/about")
def about_page():
    return FileResponse("frontend/about.html")


@app.get("/submit")
def submit_page():
    return FileResponse("frontend/submit.html")


@app.get("/status")
def status_page():
    return FileResponse("frontend/status.html")


@app.get("/agents")
def agents_page():
    return FileResponse("frontend/agents.html")


@app.get("/trending-agent")
def trending_agent_page():
    return FileResponse("frontend/trending-agent.html")


@app.get("/scout-agent")
def scout_agent_page():
    return FileResponse("frontend/scout-agent.html")


@app.get("/brandshield-agent")
def brandshield_agent_page():
    return FileResponse("frontend/brandshield-agent.html")


@app.get("/personal-watch-agent")
def personal_watch_agent_page():
    return FileResponse("frontend/personal-watch-agent.html")


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host="0.0.0.0", port=8000)
