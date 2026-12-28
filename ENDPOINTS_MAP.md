# Aegis Enterprise - Complete Endpoint Map

## Server: http://127.0.0.1:8000

---

## Frontend Routes

### Main Pages (served by root app)
- `GET /` → Home page (index.html)
- `GET /dashboard` → Live dashboard with claims feed
- `GET /about` → About page with agent explanations
- `GET /submit` → Submit claim form
- `GET /status` → Status page
- `GET /agents` → Agent overview page

### Agent Pages
- `GET /scout-agent` → Scout Agent (Financial Watchdog)
- `GET /trending-agent` → Trending Agent (Content Intelligence)
- `GET /brandshield-agent` → BrandShield Agent (Coming Soon / Placeholder)
- `GET /personal-watch-agent` → Personal Watch Agent (Coming Soon / Placeholder)

### Static Assets
- `GET /static/*` → All frontend files (CSS, JS, images)

---

## Route Access Policy (Public vs Admin)

Admin-only routes use the central `backend.auth.require_admin` dependency
(`X-API-Key` header, constant-time compare; `Authorization: Bearer <key>` also accepted).
In `ENVIRONMENT=production` (non-demo) with `ADMIN_API_KEY` unset, admin routes return
HTTP 503 (`code="admin_not_configured"`) while public routes keep working.
In development, admin routes stay open.

| Method | Path | Access | Header | Rate-Limit Tier | Side Effects |
|---|---|---|---|---|---|
| `GET` | `/api/healthz` | Public | — | Exempt | None |
| `GET` | `/api/readyz` | Public | — | Exempt | Config status only |
| `GET` | `/api/claims` | Public | — | Default | DB read |
| `GET` | `/api/claims/{claim_id}` | Public | — | Default | DB read |
| `POST` | `/api/claims/submit` | Public | — | Side-effect + daily IP quota | LLM, search, DB write |
| `GET` | `/api/dashboard/claims` | Public | — | Default | Local sample read |
| `GET` | `/api/dashboard/debug` | Public | — | Default | Local sample read |
| `POST` | `/api/explain-claim` | Public | — | Side-effect | LLM, search |
| `GET` | `/api/trending-news` | Public | — | Default | RSS fetch |
| `POST` | `/api/trending/scan` | Public (news/box-office); Admin if `instagram_url`/`instagram`/`hashtag` | `X-API-Key` (when Apify identifiers set) | Side-effect | RSS, LLM; Apify if requested |
| `POST` | `/api/scout/analyze` | Public | — | Side-effect | yfinance, RSS, LLM (`DEMO.NS` offline) |
| `POST` | `/api/defense/generate` | Public | — | Side-effect | LLM |
| `GET` | `/api/war-room/signals` | Public | — | Default | DB read |
| `GET` | `/api/feed/live` | Public | — | Default | DB read |
| `POST` | `/api/deploy-response` | Admin | `X-API-Key` | Side-effect | yfinance, DB write |
| `POST` | `/api/personal/scan` | Admin | `X-API-Key` | Side-effect | Search, Apify, LLM, Twilio alerts |

---

## Backend API Routes (Prefix: /api, mounted at root /api)

Auto-generated from `app.openapi()`. The backend `backend/main.py` mounts
under `/api`, so route paths below include the `/api` prefix as seen by clients.

### Agents

- `POST /api/defense/generate` → Generate Defense Endpoint
- `POST /api/personal/scan` → Personal Watch Scan
- `POST /api/scout/analyze` → Analyze Stock Live
- `GET /api/trending-news` → Get Trending News
- `POST /api/trending/scan` → Trending Scan

### Claims

- `GET /api/claims` → List All Claims
- `POST /api/claims/submit` → Submit Claim
- `GET /api/claims/{claim_id}` → Get Claim Status

### Dashboard

- `GET /api/dashboard/claims` → Get Dashboard Claims
- `GET /api/dashboard/debug` → Dashboard Debug
- `POST /api/explain-claim` → Explain Claim

### Frontend

- `GET /` → Index
- `GET /about` → About Page
- `GET /agents` → Agents Page
- `GET /brandshield-agent` → Brandshield Agent Page
- `GET /dashboard` → Dashboard Page
- `GET /dashboard.css` → Serve Dashboard Css
- `GET /dashboard.js` → Serve Dashboard Js
- `GET /personal-watch-agent` → Personal Watch Agent Page
- `GET /scout-agent` → Scout Agent Page
- `GET /status` → Status Page
- `GET /submit` → Submit Page
- `GET /trending-agent` → Trending Agent Page

### Health

- `GET /api/healthz` → Healthz
- `GET /api/readyz` → Readyz

### War_Room

- `POST /api/deploy-response` → Deploy Response
- `GET /api/feed/live` → Get Live Feed
- `GET /api/war-room/signals` → Get War Room Signals

---

## Environment Variables Required

```env
# LLM (OpenAI-compatible / Groq)
LLM_BASE_URL=https://api.groq.com/openai/v1
LLM_API_KEY=your-key-here
LLM_MODEL=openai/gpt-oss-120b
LLM_FALLBACK_MODEL=openai/gpt-oss-20b

# Yahoo Finance (Scout)
# Scout uses yfinance (free tier) — no API key required.

# Supabase
SUPABASE_URL=https://your-project.supabase.co
SUPABASE_SERVICE_ROLE_KEY=your-key-here
```

---

## LLM & Validation Error Codes

| HTTP Status | `detail.code` | Meaning |
|---|---|---|
| `422` | `claim_too_long` | Claim text exceeds `MAX_CLAIM_CHARS` |
| `429` | `llm_rate_limited` | LLM provider rate limited after retries |
| `502` | `llm_response_error` | LLM returned invalid JSON or unusable response after repair retry |
| `503` | `llm_not_configured` | `LLM_API_KEY` is missing/placeholder and `DEMO_MODE=false` |
| `503` | `llm_auth_failed` | `LLM_API_KEY` was rejected (HTTP 401/403) by the LLM provider |
| `504` | `llm_timeout` | LLM provider timed out after retries |

---

## Quick Start

```bash
# 1. Start server
python main.py

# 2. Open in browser
http://127.0.0.1:8000

# 3. Swagger/OpenAPI docs
http://127.0.0.1:8000/api/docs
http://127.0.0.1:8000/api/openapi.json
```
