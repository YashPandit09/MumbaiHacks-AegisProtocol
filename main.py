"""Aegis Protocol root application.

Serves the frontend (HTML pages, CSS, JS, images) and mounts the backend
JSON API at /api. Page routes live ONLY here; backend/main.py contains
API routes only (no HTML/static serving).
"""

import asyncio
import logging
import os
from contextlib import asynccontextmanager
from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, Response
from starlette.middleware.cors import CORSMiddleware as StarletteCORSMiddleware
from fastapi.staticfiles import StaticFiles
from backend.main import app as backend_app

logger = logging.getLogger(__name__)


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


# Kept for backward compatibility with the CORS test suite, which imports
# this class and calls __init__ directly to verify the production wildcard
# refusal. It is NOT used as middleware — StarletteCORSMiddleware is used instead.
class RestrictiveCORSMiddleware:
    """ASGI middleware that applies restrictive CORS based on ALLOWED_ORIGINS env var.

    - No wildcard allowed.
    - Credentials not allowed.
    - Methods limited to GET, POST, OPTIONS.
    - Headers limited to Content-Type, Authorization, X-Request-ID.
    - In production (ENVIRONMENT=production), refuses to start if '*' in origins.
    """

    def __init__(self, app):
        self.app = app
        self.allowed_origins = _get_allowed_origins()
        self.environment = os.environ.get("ENVIRONMENT", "development")
        if self.environment == "production" and "*" in self.allowed_origins:
            raise RuntimeError(
                "CORS allow_origins contains '*' in production — refuse to start. "
                "Set ALLOWED_ORIGINS to specific origins."
            )

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        # Read fresh on each request so tests can change env vars between requests
        self.allowed_origins = _get_allowed_origins()
        self.environment = os.environ.get("ENVIRONMENT", "development")
        if self.environment == "production" and "*" in self.allowed_origins:
            raise RuntimeError(
                "CORS allow_origins contains '*' in production — refuse to start. "
                "Set ALLOWED_ORIGINS to specific origins."
            )

        request = Request(scope)
        origin = request.headers.get("origin")

        # Handle OPTIONS preflight
        if request.method == "OPTIONS":
            if origin and origin in self.allowed_origins:
                response = Response(
                    content="",
                    status_code=200,
                    headers={
                        "access-control-allow-origin": origin,
                        "access-control-allow-methods": "GET, POST, OPTIONS",
                        "access-control-allow-headers": "Content-Type, Authorization, X-Request-ID",
                    },
                )
                await response(scope, receive, send)
                return
            else:
                await self.app(scope, receive, send)
                return

        async def send_wrapper(message):
            if message["type"] == "http.response.start" and origin and origin in self.allowed_origins:
                headers = dict(message.get("headers", []))
                headers[b"access-control-allow-origin"] = origin.encode()
                message["headers"] = list(headers.items())
            await send(message)

        await self.app(scope, receive, send_wrapper)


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

    asyncio.create_task(_warm_dashboard_cache())

    logger.info("=" * 60)
    logger.info("[Aegis] Application starting")
    yield

    logger.info("=" * 60)
    logger.info("[Aegis] Application shutting down")
    logger.info("=" * 60)


app = FastAPI(lifespan=lifespan)

# Validate production CORS configuration before adding middleware.
# Starlette's CORSMiddleware does not refuse '*' in production, so we check here.
_validate_cors_production()

# Add Starlette's built-in CORSMiddleware (same effective config as the
# previous custom RestrictiveCORSMiddleware, minus the per-request env re-read;
# tests reload the module so env changes are picked up on each TestClient).
app.add_middleware(
    StarletteCORSMiddleware,
    allow_origins=_get_allowed_origins(),
    allow_credentials=False,
    allow_methods=["GET", "POST", "OPTIONS"],
    allow_headers=["Content-Type", "Authorization", "X-Request-ID"],
    max_age=600,
)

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
