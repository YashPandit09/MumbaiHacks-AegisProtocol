"""Regenerate ENDPOINTS_MAP.md from app.openapi()."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient
from main import app

client = TestClient(app)
resp = client.get("/api/openapi.json")
schema = resp.json()

lines = []
lines.append("# AegisProtocol - Endpoint Map")
lines.append("")
lines.append("# Server: http://127.0.0.1:8000")
lines.append("")
lines.append("---")
lines.append("")

# Frontend routes (served by root app)
lines.append("## Frontend Routes")
lines.append("")
lines.append("### Main Pages (served by root app)")
lines.append("- `GET /` → Home page (index.html)")
lines.append("- `GET /dashboard` → Live dashboard with claims feed")
lines.append("- `GET /about` → About page with agent explanations")
lines.append("- `GET /submit` → Submit claim form")
lines.append("- `GET /status` → Status page")
lines.append("- `GET /agents` → Agent overview page")
lines.append("")
lines.append("### Agent Pages")
lines.append("- `GET /scout-agent` → Scout Agent (Financial Watchdog)")
lines.append("- `GET /trending-agent` → Trending Agent (Content Intelligence)")
lines.append("- `GET /brandshield-agent` → BrandShield Agent (Coming Soon / Placeholder)")
lines.append("- `GET /personal-watch-agent` → Personal Watch Agent (Coming Soon / Placeholder)")
lines.append("")
lines.append("### Static Assets")
lines.append("- `GET /static/*` → All frontend files (CSS, JS, images)")
lines.append("")
lines.append("---")
lines.append("")

# Backend API routes from OpenAPI
lines.append("## Backend API Routes (Prefix: /api, mounted at root /api)")
lines.append("")
lines.append("Auto-generated from `app.openapi()`. The backend `backend/main.py` mounts")
lines.append("under `/api`, so route paths below include the `/api` prefix as seen by clients.")
lines.append("")

# Group routes by tag
from collections import defaultdict

tagged_routes = defaultdict(list)
for path, methods in schema.get("paths", {}).items():
    for method, spec in methods.items():
        if method.upper() not in ("GET", "POST", "PUT", "DELETE", "PATCH"):
            continue
        tags = spec.get("tags", ["uncategorized"])
        for tag in tags:
            tagged_routes[tag].append((method.upper(), path, spec))

# Sort tags for consistent output
for tag in sorted(tagged_routes.keys()):
    lines.append(f"### {tag.title()}")
    lines.append("")
    for method, path, spec in sorted(tagged_routes[tag], key=lambda x: (x[1], x[0])):
        lines.append(f"- `{method.upper()} {path}` → {spec.get('summary', '')}")
    lines.append("")

lines.append("")
lines.append("---")
lines.append("")

# Environment variables
lines.append("## Environment Variables Required")
lines.append("")
lines.append("```env")
lines.append("# LLM (OpenAI-compatible / Groq)")
lines.append("LLM_BASE_URL=https://api.groq.com/openai/v1")
lines.append("LLM_API_KEY=your_llm_api_key_here")
lines.append("LLM_MODEL=openai/gpt-oss-120b")
lines.append("LLM_FALLBACK_MODEL=openai/gpt-oss-20b")
lines.append("")
lines.append("# Tavily Search")
lines.append("TAVILY_API_KEY=your_tavily_api_key_here")
lines.append("")
lines.append("# Supabase")
lines.append("SUPABASE_URL=https://your-project.supabase.co")
lines.append("SUPABASE_SERVICE_ROLE_KEY=your_service_role_key")
lines.append("```")
lines.append("")
lines.append("---")
lines.append("")

# Error codes
lines.append("## LLM & Validation Error Codes")
lines.append("")
lines.append("| HTTP Status | `detail.code` | Meaning |")
lines.append("|---|---|---|")
lines.append("| `422` | `claim_too_long` | Claim text exceeds `MAX_CLAIM_CHARS` |")
lines.append("| `429` | `llm_rate_limited` | LLM provider rate limited after retries |")
lines.append("| `502` | `llm_response_error` | LLM returned invalid JSON or unusable response after repair retry |")
lines.append("| `503` | `llm_not_configured` | `LLM_API_KEY` is missing/placeholder and `DEMO_MODE=false` |")
lines.append("| `503` | `llm_auth_failed` | `LLM_API_KEY` was rejected (HTTP 401/403) by the LLM provider |")
lines.append("| `504` | `llm_timeout` | LLM provider timed out after retries |")
lines.append("")
lines.append("---")
lines.append("")

# Quick start
lines.append("## Quick Start")
lines.append("")
lines.append("```bash")
lines.append("# 1. Start server")
lines.append("python main.py")
lines.append("")
lines.append("# 2. Open in browser")
lines.append("http://127.0.0.1:8000")
lines.append("")
lines.append("# 3. Swagger/OpenAPI docs")
lines.append("http://127.0.0.1:8000/api/docs")
lines.append("http://127.0.0.1:8000/api/openapi.json")
lines.append("```")

with open("ENDPOINTS_MAP.md", "w", encoding="utf-8") as f:
    f.write("\n".join(lines))
print("ENDPOINTS_MAP.md regenerated from OpenAPI spec")
