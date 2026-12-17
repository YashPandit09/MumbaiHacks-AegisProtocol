# AegisProtocol - Endpoint Map

# Server: http://127.0.0.1:8000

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

## Backend API Routes (Prefix: /api, mounted at root /api)

Auto-generated from `app.openapi()`. The backend `backend/main.py` mounts
under `/api`, so route paths below include the `/api` prefix as seen by clients.

### Agents

- `POST /defense/generate` → Generate Defense Endpoint
- `POST /personal/scan` → Personal Watch Scan
- `POST /scout/analyze` → Analyze Stock Live
- `GET /trending-news` → Get Trending News
- `POST /trending/scan` → Trending Scan

### Claims

- `GET /claims` → List All Claims
- `POST /claims/submit` → Submit Claim
- `GET /claims/{claim_id}` → Get Claim Status

### Dashboard

- `GET /dashboard/claims` → Get Dashboard Claims
- `GET /dashboard/debug` → Dashboard Debug
- `POST /explain-claim` → Explain Claim

### Health

- `GET /healthz` → Healthz
- `GET /readyz` → Readyz

### War_Room

- `POST /deploy-response` → Deploy Response
- `GET /feed/live` → Get Live Feed
- `GET /war-room/signals` → Get War Room Signals


---

## Environment Variables Required

```env
# LLM (OpenAI-compatible / Groq)
LLM_BASE_URL=https://api.groq.com/openai/v1
LLM_API_KEY=your_llm_api_key_here
LLM_MODEL=openai/gpt-oss-120b
LLM_FALLBACK_MODEL=openai/gpt-oss-20b

# Tavily Search
TAVILY_API_KEY=your_tavily_api_key_here

# Supabase
SUPABASE_URL=https://your-project.supabase.co
SUPABASE_SERVICE_ROLE_KEY=your_service_role_key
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