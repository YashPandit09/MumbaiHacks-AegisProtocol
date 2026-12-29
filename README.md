# AegisProtocol — Grounded Multi-Agent Misinformation Defense & Market Watchdog

<!-- OWNER TO CONFIRM -->
> **Top 10% — Mumbai Hacks** | Production-hardened FastAPI multi-agent platform for evidence-grounded claim verification, prompt-injection defense, and stock-anomaly correlation.
<!-- /OWNER TO CONFIRM -->

[![CI](https://github.com/YashPandit09/MumbaiHacks-AegisProtocol/actions/workflows/ci.yml/badge.svg)](https://github.com/YashPandit09/MumbaiHacks-AegisProtocol/actions/workflows/ci.yml)
![Python 3.12+](https://img.shields.io/badge/Python-3.12%2B-blue)
![FastAPI](https://img.shields.io/badge/FastAPI-API%20%2B%20UI-009688)
![Tests](https://img.shields.io/badge/tests-pytest%20hermetic-brightgreen)
![Lint](https://img.shields.io/badge/ruff-clean-brightgreen)
![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)
![Dependencies](https://img.shields.io/badge/deps-hash--locked-informational)

---

## Preview

| Home | Live Claims Dashboard |
|---|---|
| ![Home](docs/assets/home.png) | ![Live Claims Dashboard](docs/assets/dashboard.png) |

| Submit Claim | Scout Agent (Market Watchdog) |
|---|---|
| ![Submit Claim](docs/assets/submit.png) | ![Scout Agent](docs/assets/scout-agent.png) |

<!-- TODO(owner): add screenshot of /status (claim polling progress, citations, fallback-model badge) -->
<!-- TODO(owner): add screenshot of /trending-agent -->
<!-- TODO(owner): add screenshot of /personal-watch-agent (admin key field in memory) -->
<!-- TODO(owner): add screenshot of /brandshield-agent -->

---

## Why AegisProtocol?

Viral misinformation moves faster than manual fact-checking — and can move equity prices, brand sentiment, and public health decisions before a rebuttal ships. Standard LLM wrappers fail here because they hallucinate citations, get steered by prompt injections inside scraped web pages, and report inflated confidence from duplicated sources.

**AegisProtocol** addresses those failure modes with a **grounded, evidence-gated multi-agent pipeline**:
1. **No citation, no verdict (Evidence):** Every claim triggers 1–3 neutral web search queries (including a fact-check query), deduplicates and ranks sources by quality tier (with UGC/open-blog platforms denylisted), and validates every cited `source_id` against the retrieved set — hallucinated IDs are dropped. Each `supports`/`contradicts` citation must also include a 4–25 word `quote` verified as a normalized substring of **that** source's retrieved title/snippet; otherwise it is demoted to `bearing="context"`, `relevance="medium"`, `stance="neutral"`. This quote check verifies only that the cited text exists in the retrieved snippet — not that the model's reading or conclusion is semantically correct. Quotes are not persisted to the database schema (`quote_verified` is computed server-side in memory for gating and confidence caps).
2. **Deterministic confidence estimate caps:** Reports a **confidence estimate capped by evidence quality** (not a calibrated probability) on **distinct canonical domains** (normalizing `www.`/`m.`/`amp.`/`mobile.`, stripping `/amp` and tracking params, public-suffix aware): only `relevance="high"` evidence counts toward agreement — `≤ 0.50` for `< 2` sources, `≤ 0.60` for zero high-relevance agreeing tier-1/tier-2 domains, `≤ 0.75` for 1 domain or tier-3 only, `≤ 0.85` for `< 2` agreeing vetted domains, `≤ 0.90` for tier-2 agreement without an agreeing tier-1 domain, and `≤ 0.97` max (requires `≥ 1` agreeing tier-1 domain; never `0.99`).
3. **Adversarial input safety:** Claim text and untrusted web snippets are delimiter-neutralized inside `<claim>` / `<source>` tags before reaching the judge prompt; the frontend enforces XSS-linted DOM rendering (`textContent`/`createElement`), zero inline `onclick` handlers, and SHA-384 SRI on external Chart.js scripts.
4. **Resilient LLM client:** OpenAI-compatible async client (Groq default) with per-loop concurrency semaphore, shared 429 cooldown honoring `Retry-After`, automatic `json_schema` → `json_object` downgrade with capability table & caching, repair retry, fallback model, and live call/token/429 metrics.
5. **Market & media agents:** `ScoutAgent` correlates ticker volatility via Z-score anomaly detection and linear-regression trend projection (zero-network synthetic `DEMO.NS` mode), while `TrendingAgent` and `PersonalWatchAgent` track news/social threats with defense-statement generation.

---

## Architecture

```mermaid
flowchart LR
    UI["Web UI (frontend/)"] --> Root["Root FastAPI (main.py)"]
    Root --> API["Backend API (/api, backend/main.py)"]
    API --> Public["Public Routes (claims, dashboard, explain, scout, defense, trending news, health)"]
    API --> Admin["Admin routes (X-API-Key): deploy-response (yfinance + DB write), personal/scan (DuckDuckGo/Apify/alerts), trending/scan with Apify identifiers"]
    Public --> Pipeline["Claim Pipeline (backend/services/claim_pipeline.py)"]
    Pipeline --> LLM["LLM Provider (backend/services/llm_client.py)"]
    Pipeline --> Search["Tavily Search (backend/services/search_client.py)"]
    Pipeline --> DB["Supabase / In-Memory Fallback (backend/db/database.py)"]
    Public --> Scout["Scout Agent (backend/agents/scout_agent.py)"]
    Scout --> YF["yfinance"]
    Admin --> YF
    Admin --> DDGS["DuckDuckGo (ddgs)"]
    Admin --> Apify["Apify"]
    Admin --> DB
```

### Submit Claim Sequence

```mermaid
sequenceDiagram
    participant U as User / Browser
    participant API as FastAPI (backend/main.py, claims.py)
    participant W as Background Worker (claim_worker.py)
    participant P as Claim Pipeline (claim_pipeline.py)
    participant S as Search (Tavily / ddgs)
    participant L as LLM Client (llm_client.py)
    participant DB as Supabase / In-Memory

    U->>API: POST /api/claims/submit
    API->>API: Rate limit (RATE_LIMIT_DEFAULT, RATE_LIMIT_SIDE_EFFECT)
    API->>API: Daily per-IP quota (MAX_CLAIMS_PER_IP_PER_DAY)
    API->>DB: Insert claim (status=pending)
    API-->>W: Enqueue process_claim(claim_id)
    API-->>U: 200 {claim_id, status: pending}
    W->>P: verify_claim_grounded(claim_text)
    P->>L: Query generation (structured JSON)
    P->>S: Search retrieved sources
    P->>L: Judge call with wrapped claim and sources
    P->>P: Validate cited source_ids and apply confidence caps
    P-->>W: Verdict, confidence, validated evidence, model_used
    W->>DB: Store final result (status=completed)
    U->>API: Poll GET /api/claims/{claim_id}
    API->>DB: Read claim and evidence
    API-->>U: Status, verdict, capped confidence, evidence
```

---

## Security Model

Only controls implemented in this repository are listed below:

| Control | Implementation |
|---|---|
| Public vs admin-only routes (`X-API-Key` constant-time match; `503 admin_not_configured` in prod when unset) | `backend/auth.py`, `backend/routers/war_room.py`, `backend/routers/agents.py` |
| Tiered per-IP sliding-window rate limits (`RATE_LIMIT_DEFAULT`, `RATE_LIMIT_SIDE_EFFECT`) | `backend/main.py` |
| Daily per-IP claim quota (`MAX_CLAIMS_PER_IP_PER_DAY`) | `backend/main.py` |
| Process-wide UTC daily LLM call budget & `Retry-After` fast-fail (`LLM_DAILY_CALL_BUDGET`, `LLM_MAX_WAIT_SECONDS`) | `backend/services/llm_client.py` |
| Request body size cap (`413`) and JSON `Content-Type` check (`415`) | `backend/main.py` |
| Strict CSP, defensive headers, and HSTS when `ENVIRONMENT=production` | `main.py` |
| `TrustedHostMiddleware` and strict CORS (`*` refused in production) | `main.py` |
| API docs disabled by default when `ENVIRONMENT=production` (`ENABLE_DOCS`) | `backend/config.py`, `backend/main.py` |
| Prompt-injection delimiter neutralization (`<claim>`, `<source>`) | `backend/services/prompt_safety.py` |
| Secret redaction and untrusted input truncation in logs | `backend/log_redaction.py` |
| Secret scanning with custom provider rules and reviewed history baseline | `.gitleaks.toml`, `.pre-commit-config.yaml`, `.gitleaks-baseline.json` |
| Hash-locked dependencies | `requirements.in`, `requirements.txt`, `requirements-dev.in`, `requirements-dev.txt` |
| CI gates (ruff, compileall, pre-commit, gitleaks, pytest, pip-audit, offline `verify_all`, Docker smoke build, Dependabot) | `.github/workflows/ci.yml`, `.github/dependabot.yml`, `scripts/verify_all.py` |

See [SECURITY.md](SECURITY.md) for vulnerability reporting and scope.

---

## Limits and Free-Tier Constraints

- **Daily LLM call budget (`LLM_DAILY_CALL_BUDGET`):** Optional process-wide cap per UTC day. When reached, user-facing routes return HTTP `503` with `code="llm_budget_exhausted"` and a `Retry-After` header until the next UTC midnight (`0` disables the cap).
- **Provider quotas and backoff (`LLM_MAX_WAIT_SECONDS`, `LLM_FALLBACK_MODEL`):** External LLM APIs enforce per-minute and per-day request limits (HTTP `429`). Each model has its own cooldown window; on a daily quota error or a `Retry-After` exceeding `LLM_MAX_WAIT_SECONDS`, the client immediately tries `LLM_FALLBACK_MODEL` once before failing fast.
- **Supabase free-tier pausing:** Hosted free-tier Supabase projects pause after inactivity and return errors until resumed; omit `SUPABASE_URL` / `SUPABASE_SERVICE_ROLE_KEY` to run with the in-memory store for local demos.
- **Cold starts:** Hosted containers and serverless runtimes may take extra time on the first request after idle periods, and first-request lazy initialization constructs agent/client instances on demand.

---

## Key Engineering Highlights

| Area | What Was Built |
|---|---|
| **Grounded Verification** | Query generation → concurrent search → canonical URL/domain dedupe (max 2/domain) → denylist & tier ranking (`.gov`, `.edu`, `.ac.<cc>`, fact-checkers, `TRUSTED_NEWS_DOMAINS`) → structured Pydantic judge (`bearing` → `stance`) → hallucinated-citation stripping → deterministic confidence caps. |
| **LLM Reliability** | Single OpenAI-compatible client (`openai/gpt-oss-120b` primary, `20b` fallback) with strict JSON schema sanitizer, `llm_capabilities.json` pre-routing, runtime `json_schema` → `json_object` downgrade cache, repair retry, shared 429 cooldown, and `LLMMetrics` tracking. |
| **Security Hardening** | `TrustedHostMiddleware` (`ALLOWED_HOSTS`), strict CORS (refuses `*` in production), optional/production-fail-closed `ADMIN_API_KEY` auth (`401`/`503`) on mutating `POST` routes, tiered per-IP rate limits (`RATE_LIMIT_DEFAULT=60/min`, `RATE_LIMIT_SIDE_EFFECT=10/min`, `MAX_CLAIMS_PER_IP_PER_DAY=20`, `TRUSTED_PROXY_COUNT`), `MAX_BODY_BYTES=65536` (`413`), JSON-only `POST` enforcement (`415`), `ENABLE_DOCS` toggle, defensive headers + strict CSP (`script-src` without `'unsafe-inline'`, HSTS in production), secret redaction + log/stdout/stderr canary scanning, zero inline event handlers or inline `<script>` blocks, SRI-pinned Chart.js, `gitleaks` pre-commit hook. |
| **Verification & Testing** | **Live eval (`eval/claims.jsonl`, pinned 21-claim dev set):** TODO: fill from a local run on the pinned set (`python scripts/eval_claims.py --tier-report`). **Live E2E (`scripts/verify_all.py --sections 5 --live`):** TODO: fill from a local run on the pinned set. Hermetic pytest suite (`python -m pytest -q`), 4-config route smoke harness (`scripts/smoke_routes.py`), 7-section audit runner (`scripts/verify_all.py`), `ruff` + `compileall` + `gitleaks` + `pip-audit` CI workflow. |

---

## Tech Stack

- **API & Web Server:** Python 3.12+, FastAPI, Uvicorn, Pydantic v2, `pydantic-settings`, `python-dotenv`
- **AI & Search:** OpenAI SDK (`AsyncOpenAI`, Groq-compatible), Tavily API (via `httpx`), `ddgs` (DuckDuckGo fallback)
- **Market, Social & Alerting:** `yfinance`, `pandas`, `numpy`, `feedparser`, `requests`, `apify-client`, `twilio`
<!-- OWNER TO CONFIRM -->
- **Storage & Dataset:** Supabase (PostgreSQL, optional with in-memory fallback); gzipped WELFake sample (`backend/data/dashboard_sample.jsonl.gz`, 5,000 claims, ~207 KB — 86.1% smaller than the original 1.49 MB XLSX)
<!-- /OWNER TO CONFIRM -->
- **Frontend:** Vanilla HTML/CSS/JS served by FastAPI, Chart.js 4.4.1 (SRI-verified)
- **Quality & Supply Chain:** `pytest`, `ruff`, `pip-audit`, hash-locked `requirements.txt` / `requirements-dev.txt` (`pip-tools`), GitHub Actions CI

---

## Quickstart

### 1. Install
```bash
git clone https://github.com/YashPandit09/MumbaiHacks-AegisProtocol.git
cd MumbaiHacks-AegisProtocol
python -m venv .venv
source .venv/bin/activate   # Windows PowerShell: .\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
pip install -r requirements-dev.txt   # optional: tests, ruff, pip-audit
```

### 2. Run Instantly in Demo Mode (No API Keys Needed)
```bash
cp .env.example .env
# Set DEMO_MODE=true in .env (or pass inline):
DEMO_MODE=true uvicorn main:app --host 127.0.0.1 --port 8000
```
Windows PowerShell:
```powershell
$env:DEMO_MODE="true"; uvicorn main:app --host 127.0.0.1 --port 8000
```

| URL | View |
|---|---|
| `http://127.0.0.1:8000/` | Landing page & overview |
| `http://127.0.0.1:8000/dashboard` | Live claims feed & Chart.js analytics |
| `http://127.0.0.1:8000/submit` | Submit a claim for grounded verification |
| `http://127.0.0.1:8000/scout-agent` | Scout financial watchdog (try `DEMO.NS` for zero-network demo) |
| `http://127.0.0.1:8000/trending-agent` | Trending intelligence & sentiment feed |
| `http://127.0.0.1:8000/api/docs` | Interactive OpenAPI / Swagger UI |

*(Note: `/brandshield-agent` and `/personal-watch-agent` are currently preview/roadmap UI pages; their backing API routes are implemented under `/api/defense/generate` and `/api/personal/scan`.)*

### Run with Docker
```bash
docker build -t aegisprotocol .
docker run --rm -p 8000:8000 -e DEMO_MODE=true aegisprotocol
```

### 3. Configure Live API Keys (Optional)

Edit `.env` (gitignored — never commit real keys; see [docs/KEY_ROTATION.md](docs/KEY_ROTATION.md)):

| Variable | Purpose | Required | Source |
|---|---|---|---|
| `LLM_API_KEY` | OpenAI-compatible LLM key | Yes (unless `DEMO_MODE=true`) | https://console.groq.com/keys |
| `LLM_BASE_URL` | Provider endpoint | No (default Groq) | `https://api.groq.com/openai/v1` |
| `TAVILY_API_KEY` | Primary web search grounding | No (falls back to `ddgs`) | https://app.tavily.com/ |
| `SEARCH_PROVIDER` | `tavily` \| `duckduckgo` \| `none` | No (default `tavily`) | — |
| `APIFY_TOKEN` | Social scraping (Trending / Personal Watch) | No | https://console.apify.com/ |
| `SUPABASE_URL` / `SUPABASE_SERVICE_ROLE_KEY` | Persistent DB (in-memory fallback if omitted) | No | Supabase → Settings → API |
| `TWILIO_*` | WhatsApp/SMS critical alerts | No | https://www.twilio.com/ |
| `ALLOWED_ORIGINS` | Comma-separated CORS origins (`*` blocked in prod) | No | Default `http://localhost:8000` |
| `ALLOWED_HOSTS` | Comma-separated `TrustedHostMiddleware` hosts | No | Default `localhost,127.0.0.1,testserver` |
| `ENABLE_DOCS` | Expose `/api/docs` and `/api/openapi.json` | No | Default `true` outside production; `false` when `ENVIRONMENT=production` (if unset) |
| `MAX_BODY_BYTES` | Max mutating API request body size (`413`) | No | Default `65536` |
| `RATE_LIMIT_DEFAULT` | General API requests/min per IP (`429`) | No | Default `60` |
| `RATE_LIMIT_SIDE_EFFECT` | Side-effect `POST` requests/min per IP (`429`) | No | Default `10` |
| `MAX_CLAIMS_PER_IP_PER_DAY` | `POST /api/claims/submit` per IP per UTC day (`0` = off) | No | Default `20` |
| `TRUSTED_PROXY_COUNT` | Reverse-proxy hops trusted for `X-Forwarded-For` (`0` = ignore header) | No | Default `0` |
| `LLM_DAILY_CALL_BUDGET` | Process-wide UTC-day LLM call cap (`503 llm_budget_exhausted`, `0` = off) | No | Default `0` |
| `DEMO_MODE` | Synthetic/labeled demo responses | No | `true` \| `false` |
| `ADMIN_API_KEY` | Protects admin-only routes (`X-API-Key` canonical header; `Bearer` accepted); fails closed (`503 admin_not_configured`) in production | No (required for admin routes when `ENVIRONMENT=production`) | `openssl rand -hex 32` |

### Route Access Policy (Public vs Admin)

| Access | Routes | Protections |
|---|---|---|
| **Public** | `GET /api/healthz`, `GET /api/readyz`, `GET /api/claims*`, `GET /api/dashboard/*`, `GET /api/trending-news`, `GET /api/war-room/signals`, `GET /api/feed/live`, `POST /api/claims/submit`, `POST /api/explain-claim`, `POST /api/trending/scan` *(news/box-office only)*, `POST /api/scout/analyze`, `POST /api/defense/generate` | Rate-limited (`RATE_LIMIT_DEFAULT` / `RATE_LIMIT_SIDE_EFFECT`), daily per-IP claim quota (`MAX_CLAIMS_PER_IP_PER_DAY`), UTC LLM budget (`LLM_DAILY_CALL_BUDGET`) |
| **Admin-Only** | `POST /api/deploy-response`, `POST /api/personal/scan`, and `POST /api/trending/scan` when Apify identifiers (`instagram_url`, `instagram`, `hashtag`) are passed | `X-API-Key` constant-time match against `ADMIN_API_KEY` (`401` on missing/wrong key; `503 {"code":"admin_not_configured"}` in production when unset; open in development). Full table: [ENDPOINTS_MAP.md](ENDPOINTS_MAP.md). |

#### Using Another OpenAI-Compatible Provider
`backend/services/llm_client.py` uses `AsyncOpenAI`, so you can switch away from Groq by overriding three env vars in `.env`:
```bash
LLM_BASE_URL=https://api.openai.com/v1   # or OpenRouter, Together, local vLLM/Ollama
LLM_MODEL=<provider-model-id>
LLM_FALLBACK_MODEL=<fallback-model-id>
LLM_API_KEY=your-key-here
```
If the provider rejects `json_schema` structured outputs, `llm_client.py` automatically downgrades and caches `json_object` per `(model, schema)`.

To initialize Supabase tables, run `backend/setup_aegis_db.sql` (see [SUPABASE_SCHEMA.md](SUPABASE_SCHEMA.md)) or `python scripts/setup_database.py`.

---

## Development, Verification & Evaluation

```bash
ruff check backend scripts tests
python -m compileall -q backend scripts tests
pytest -q                                 # fast hermetic tests (excludes @pytest.mark.slow)
pytest -m slow -q                         # slow audit tests (e.g. full offline verify_all guard check)
python scripts/smoke_routes.py            # 4-config route & error-contract smoke tests
python scripts/verify_all.py --sections 1,2,3,4,6,7   # offline audit (CI runs this as its own step)
python scripts/verify_all.py --live       # live E2E audit (requires real API keys)
python scripts/eval_claims.py --tier-report   # 21-claim live evaluation harness
```

To regenerate hash-locked dependency files:
```bash
pip-compile --generate-hashes --output-file=requirements.txt requirements.in
pip-compile --allow-unsafe --generate-hashes --output-file=requirements-dev.txt requirements-dev.in
```

---

## Documentation & Pitch Kit

- **Pitch & Resume Kit:** [docs/PITCH_AND_RESUME.md](docs/PITCH_AND_RESUME.md) — ready-to-use resume bullets, 60-second pitch, and architecture Q&A
- **Endpoint Reference:** [ENDPOINTS_MAP.md](ENDPOINTS_MAP.md)
- **Remediation & Audit Log:** [docs/H0-H5_REMEDIATION_REPORT.md](docs/H0-H5_REMEDIATION_REPORT.md) · [docs/AUDIT.md](docs/AUDIT.md)
- **Evaluation Results:** [docs/EVALUATION.md](docs/EVALUATION.md) — pinned 21-claim dev set (`TODO: fill from a local run on the pinned set`), limitations, and Section 5 E2E template

### Limitations
The evaluation set (`eval/claims.jsonl`) is a small hand-labelled development set (21 claims). Prompts and pipeline logic were developed while looking at earlier dev claims, so any score measured on it will be optimistic. Live results also depend on free-tier provider limits (rate limits, daily request caps, and variable `Retry-After` waits) and live web search drift over time.
- **Environment & Rotation:** [ENV_SETUP.md](ENV_SETUP.md) · [docs/KEY_ROTATION.md](docs/KEY_ROTATION.md)

---

## Credits

This project began as a team hackathon project. Git commit authors (`git shortlog -sn --all`, names only):
- YashPandit09 / Yash Pandit
- Shaunak Rane

Production hardening, the retrieval-grounded pipeline, automated tests, security controls, and CI were done afterwards by the repository owner.
