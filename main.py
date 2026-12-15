"""Aegis Protocol root application.

Serves the frontend (HTML pages, CSS, JS, images) and mounts the backend
JSON API at /api. Page routes live ONLY here; backend/main.py contains
API routes only (no HTML/static serving).
"""

import asyncio
import logging
from contextlib import asynccontextmanager
from fastapi import FastAPI
from fastapi.responses import FileResponse
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from backend.main import app as backend_app

logger = logging.getLogger(__name__)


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

    # Safe config summary (no secrets)
    try:
        from backend.config import get_settings
        settings = get_settings()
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

    asyncio.create_task(_warm_dashboard_cache())

    logger.info("=" * 60)

    yield

    # --- Shutdown ---
    logger.info("=" * 60)
    logger.info("[Aegis] Application shutting down")
    logger.info("=" * 60)


app = FastAPI(lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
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
