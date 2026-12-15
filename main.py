"""Aegis Protocol root application.

Serves the frontend (HTML pages, CSS, JS, images) and mounts the backend
JSON API at /api. Page routes live ONLY here; backend/main.py contains
API routes only (no HTML/static serving).
"""

from fastapi import FastAPI
from fastapi.responses import FileResponse
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from backend.main import app as backend_app

app = FastAPI()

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
