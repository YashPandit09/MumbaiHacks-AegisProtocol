"""Generate ENDPOINTS_MAP.md from the root FastAPI app + mounted backend app OpenAPI specs."""

import sys
from pathlib import Path
from collections import defaultdict

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from main import app as root_app  # noqa: E402
from backend.main import app as backend_app  # noqa: E402


def collect_routes(app_instance, prefix=""):
    """Extract (method, path, tags, summary) from an app's OpenAPI spec."""
    openapi = app_instance.openapi()
    paths = openapi.get("paths", {})
    routes = []
    for path, methods in paths.items():
        for method, details in methods.items():
            if method in ("get", "post", "put", "delete", "patch", "options", "head"):
                summary = details.get("summary") or details.get("description") or ""
                tags = details.get("tags", [])
                tag_str = ",".join(tags) if tags else ""
                full_path = prefix + path if prefix else path
                routes.append(
                    (method.upper(), full_path, tag_str, summary.strip().replace("\n", " ")[:80])
                )
    return routes


# Root app routes (frontend pages)
root_routes = collect_routes(root_app)

# Backend app routes (API), prefixed with /api
api_routes = collect_routes(backend_app, prefix="/api")

all_routes = root_routes + api_routes
all_routes.sort(key=lambda r: (r[1], r[0]))

# Build the markdown
lines = []
lines.append("# Aegis Enterprise - Complete Endpoint Map")
lines.append("")
lines.append("## Server: http://127.0.0.1:8000")
lines.append("")
lines.append("---")
lines.append("")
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
lines.append("- `/static` mount → All frontend files (CSS, JS, images)")
lines.append("")
lines.append("---")
lines.append("")
lines.append("## Route Access Policy (Public vs Admin)")
lines.append("")
lines.append("Admin-only routes use the central `backend.auth.require_admin` dependency")
lines.append(
    "(`X-API-Key` header, constant-time compare; `Authorization: Bearer <key>` also accepted)."
)
lines.append(
    "In `ENVIRONMENT=production` (non-demo) with `ADMIN_API_KEY` unset, admin routes return"
)
lines.append('HTTP 503 (`code="admin_not_configured"`) while public routes keep working.')
lines.append("In development, admin routes stay open.")
lines.append("")
lines.append("| Method | Path | Access | Header | Rate-Limit Tier | Side Effects |")
lines.append("|---|---|---|---|---|---|")
_POLICY_ROWS = [
    ("GET", "/api/healthz", "Public", "—", "Exempt", "None"),
    ("GET", "/api/readyz", "Public", "—", "Exempt", "Config status only"),
    ("GET", "/api/claims", "Public", "—", "Default", "DB read"),
    ("GET", "/api/claims/{claim_id}", "Public", "—", "Default", "DB read"),
    (
        "POST",
        "/api/claims/submit",
        "Public",
        "—",
        "Side-effect + daily IP quota",
        "LLM, search, DB write",
    ),
    ("GET", "/api/dashboard/claims", "Public", "—", "Default", "Local sample read"),
    ("GET", "/api/dashboard/debug", "Public", "—", "Default", "Local sample read"),
    ("POST", "/api/explain-claim", "Public", "—", "Side-effect", "LLM, search"),
    ("GET", "/api/trending-news", "Public", "—", "Default", "RSS fetch"),
    (
        "POST",
        "/api/trending/scan",
        "Public (news/box-office); Admin if `instagram_url`/`instagram`/`hashtag`",
        "`X-API-Key` (when Apify identifiers set)",
        "Side-effect",
        "RSS, LLM; Apify if requested",
    ),
    (
        "POST",
        "/api/scout/analyze",
        "Public",
        "—",
        "Side-effect",
        "yfinance, RSS, LLM (`DEMO.NS` offline)",
    ),
    ("POST", "/api/defense/generate", "Public", "—", "Side-effect", "LLM"),
    ("GET", "/api/war-room/signals", "Public", "—", "Default", "DB read"),
    ("GET", "/api/feed/live", "Public", "—", "Default", "DB read"),
    ("POST", "/api/deploy-response", "Admin", "`X-API-Key`", "Side-effect", "yfinance, DB write"),
    (
        "POST",
        "/api/personal/scan",
        "Admin",
        "`X-API-Key`",
        "Side-effect",
        "Search, Apify, LLM, Twilio alerts",
    ),
]
for method, path, access, header, tier, fx in _POLICY_ROWS:
    lines.append(f"| `{method}` | `{path}` | {access} | {header} | {tier} | {fx} |")
lines.append("")
lines.append("---")
lines.append("")
lines.append("## Backend API Routes (Prefix: /api, mounted at root /api)")
lines.append("")
lines.append("Auto-generated from `app.openapi()`. The backend `backend/main.py` mounts")
lines.append("under `/api`, so route paths below include the `/api` prefix as seen by clients.")
lines.append("")

# Group by tags
by_tag = defaultdict(list)
for method, path, tags, summary in all_routes:
    tag_list = [t for t in tags.split(",") if t]
    if not tag_list:
        tag_list = ["frontend"]
    for tag in tag_list:
        by_tag[tag].append((method, path, summary))

for tag in sorted(by_tag.keys()):
    lines.append(f"### {tag.title()}")
    lines.append("")
    for method, path, summary in sorted(by_tag[tag], key=lambda r: (r[1], r[0])):
        lines.append(f"- `{method} {path}` → {summary}")
    lines.append("")

# Double-prefix check
double_api = [r for r in all_routes if "/api/api" in r[1]]
if double_api:
    lines.append("## WARNING: Double-Prefix Routes")
    lines.append("")
    for method, path, tags, summary in double_api:
        lines.append(f"- `{method} {path}` → {summary}")
    lines.append("")

# Duplicate check
seen = set()
dupes = []
for method, path, tags, summary in all_routes:
    key = (method, path)
    if key in seen:
        dupes.append(key)
    seen.add(key)
if dupes:
    lines.append("## WARNING: Duplicate Routes")
    lines.append("")
    for method, path in dupes:
        lines.append(f"- `{method} {path}`")
    lines.append("")

lines.append("---")
lines.append("")
lines.append("## Environment Variables Required")
lines.append("")
lines.append("```env")
lines.append("# LLM (OpenAI-compatible / Groq)")
lines.append("LLM_BASE_URL=https://api.groq.com/openai/v1")
lines.append("LLM_API_KEY=your-key-here")
lines.append("LLM_MODEL=openai/gpt-oss-120b")
lines.append("LLM_FALLBACK_MODEL=openai/gpt-oss-20b")
lines.append("")
lines.append("# Yahoo Finance (Scout)")
lines.append("# Scout uses yfinance (free tier) — no API key required.")
lines.append("")
lines.append("# Supabase")
lines.append("SUPABASE_URL=https://your-project.supabase.co")
lines.append("SUPABASE_SERVICE_ROLE_KEY=your-key-here")
lines.append("```")
lines.append("")
lines.append("---")
lines.append("")
lines.append("## LLM & Validation Error Codes")
lines.append("")
lines.append("| HTTP Status | `detail.code` | Meaning |")
lines.append("|---|---|---|")
lines.append("| `422` | `claim_too_long` | Claim text exceeds `MAX_CLAIM_CHARS` |")
lines.append("| `429` | `llm_rate_limited` | LLM provider rate limited after retries |")
lines.append(
    "| `502` | `llm_response_error` | LLM returned invalid JSON or unusable response after repair retry |"
)
lines.append(
    "| `503` | `llm_not_configured` | `LLM_API_KEY` is missing/placeholder and `DEMO_MODE=false` |"
)
lines.append(
    "| `503` | `llm_auth_failed` | `LLM_API_KEY` was rejected (HTTP 401/403) by the LLM provider |"
)
lines.append("| `504` | `llm_timeout` | LLM provider timed out after retries |")
lines.append("")
lines.append("---")
lines.append("")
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

output = "\n".join(lines) + "\n"
Path("ENDPOINTS_MAP.md").write_text(output, encoding="utf-8")
print(f"Generated ENDPOINTS_MAP.md with {len(all_routes)} routes")

# Console verification
print("\nMethod | Path | Tags | Summary")
print("-------|------|------|--------")
for method, path, tags, summary in all_routes:
    print(f"{method} | {path} | {tags} | {summary}")

print(f"\nOK: {len(all_routes)} routes, {len(double_api)} double-prefix, {len(dupes)} duplicates")
