# AegisProtocol — Grounded Multi-Agent Misinformation Defense & Market Watchdog

> **Top 10% — Mumbai Hacks** | Production-hardened FastAPI multi-agent platform for evidence-grounded claim verification, prompt-injection defense, and stock-anomaly correlation.

[![CI](https://github.com/YashPandit09/MumbaiHacks-AegisProtocol/actions/workflows/ci.yml/badge.svg)](https://github.com/YashPandit09/MumbaiHacks-AegisProtocol/actions/workflows/ci.yml)
![Python 3.12+](https://img.shields.io/badge/Python-3.12%2B-blue)
![FastAPI](https://img.shields.io/badge/FastAPI-API%20%2B%20UI-009688)
![Tests](https://img.shields.io/badge/tests-194%20passing-brightgreen)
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

---

## Why AegisProtocol?

Viral misinformation moves faster than manual fact-checking — and can move equity prices, brand sentiment, and public health decisions before a rebuttal ships. Standard LLM wrappers fail here because they hallucinate citations, get steered by prompt injections inside scraped web pages, and report inflated confidence from duplicated sources.

**AegisProtocol** addresses those failure modes with a **grounded, evidence-gated multi-agent pipeline**:
1. **No citation, no verdict:** Every claim triggers 1–3 neutral web search queries (including a fact-check query), deduplicates and ranks sources by quality tier, and validates every cited `source_id` against the retrieved set — hallucinated IDs are dropped.
2. **Deterministic confidence caps:** Confidence is capped on **distinct canonical domains** (normalizing `www.`/`m.`/`amp.`/`mobile.`, stripping `/amp` and tracking params, public-suffix aware): `≤ 0.50` for `< 2` sources, `≤ 0.60` for zero agreeing tier-1/tier-2 domains, `≤ 0.75` for 1 domain or tier-3 only, `≤ 0.85` for `< 2` agreeing vetted domains, and `≤ 0.97` max (never `0.99`).
3. **Adversarial input safety:** Claim text and untrusted web snippets are delimiter-neutralized inside `<claim>` / `<source>` tags before reaching the judge prompt; the frontend enforces XSS-linted DOM rendering (`textContent`/`createElement`), zero inline `onclick` handlers, and SHA-384 SRI on external Chart.js scripts.
4. **Resilient LLM client:** OpenAI-compatible async client (Groq default) with per-loop concurrency semaphore, shared 429 cooldown honoring `Retry-After`, automatic `json_schema` → `json_object` downgrade with capability table & caching, repair retry, fallback model, and live call/token/429 metrics.
5. **Market & media agents:** `ScoutAgent` correlates ticker volatility via Z-score anomaly detection and linear-regression trend projection (zero-network synthetic `DEMO.NS` mode), while `TrendingAgent` and `PersonalWatchAgent` track news/social threats with defense-statement generation.

---

## Architecture

```mermaid
flowchart LR
    UI["Web UI (frontend/)<br/>10 pages + Chart.js (SRI)"] --> Root["Root FastAPI (main.py)<br/>CORS · Security Headers · Request ID"]
    Root --> API["Backend API (/api)<br/>Rate Limit · 1 MiB Body Cap · GZip"]

    API --> Claims["Claims Router<br/>claim_pipeline.py"]
    API --> Agents["Agents Router<br/>Scout · Trending · Personal · Defense"]
    API --> Dash["Dashboard & War Room<br/>dashboard_loader.py"]
    API --> Health["Health Probes<br/>/healthz · /readyz"]

    Claims --> SQ["source_quality.py<br/>Canonical URL/Domain · Tier Lists"]
    Claims --> PS["prompt_safety.py<br/>Delimiter Neutralization"]
    Claims --> Search["Tavily / DuckDuckGo (ddgs)"]
    Claims --> LLM["llm_client.py<br/>Strict Schema · Retry · Fallback · Metrics"]
    Agents --> YF["yfinance / RSS / Apify / Twilio"]
    Claims --> DB["Supabase (PostgreSQL)<br/>or In-Memory Fallback"]
```

---

## Key Engineering Highlights

| Area | What Was Built |
|---|---|
| **Grounded Verification** | Query generation → concurrent search → canonical URL/domain dedupe (max 2/domain) → denylist & tier ranking (`.gov`, `.edu`, `.ac.<cc>`, fact-checkers, `TRUSTED_NEWS_DOMAINS`) → structured Pydantic judge (`bearing` → `stance`) → hallucinated-citation stripping → deterministic confidence caps. |
| **LLM Reliability** | Single OpenAI-compatible client (`openai/gpt-oss-120b` primary, `20b` fallback) with strict JSON schema sanitizer, `llm_capabilities.json` pre-routing, runtime `json_schema` → `json_object` downgrade cache, repair retry, shared 429 cooldown, and `LLMMetrics` tracking. |
| **Security Hardening** | Strict CORS (refuses `*` in production), optional/production-fail-closed `ADMIN_API_KEY` auth (`401`/`503`) on mutating routes, per-IP sliding-window rate limiter (`429` + `Retry-After`), 1 MiB body limit (`413`), `X-Content-Type-Options` / `X-Frame-Options` / `Referrer-Policy` headers, secret redaction + log/stdout/stderr canary scanning, zero inline event handlers, SRI-pinned Chart.js, XSS lint test suite. |
| **Verification & Testing** | **20/21 (95.2%) live eval accuracy** (`eval/claims.jsonl`, `openai/gpt-oss-120b` + Tavily, `baseline`; `structured` scored `19/21` / `90.5%` with automatic `20b` failover after hitting Groq's `100 RPD` cap; prompt-injection case passed in both), **22/22 live Supabase E2E checks** (`5.9s` avg claim latency, `0` fallbacks/schema downgrades, `3` claims / `11` evidence rows persisted), **194 hermetic pytest tests** (network-guarded, fake LLM/search), 4-config route smoke harness (`scripts/smoke_routes.py`), 7-section audit runner (`scripts/verify_all.py`), `ruff` + `compileall` CI workflow. |

---

## Tech Stack

- **API & Web Server:** Python 3.12+, FastAPI, Uvicorn, Pydantic v2, `pydantic-settings`, `python-dotenv`
- **AI & Search:** OpenAI SDK (`AsyncOpenAI`, Groq-compatible), Tavily API (via `httpx`), `ddgs` (DuckDuckGo fallback)
- **Market, Social & Alerting:** `yfinance`, `pandas`, `numpy`, `feedparser`, `requests`, `apify-client`, `twilio`
- **Storage & Dataset:** Supabase (PostgreSQL, optional with in-memory fallback); gzipped WELFake sample (`backend/data/dashboard_sample.jsonl.gz`, 5,000 claims, ~207 KB — 86.1% smaller than the original 1.49 MB XLSX)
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
| `DEMO_MODE` | Synthetic/labeled demo responses | No | `true` \| `false` |
| `ADMIN_API_KEY` | Protects mutating API routes (`X-API-Key` or `Bearer`); mandatory in production | No (required when `ENVIRONMENT=production`) | `openssl rand -hex 32` |

To initialize Supabase tables, run `backend/setup_aegis_db.sql` (see [SUPABASE_SCHEMA.md](SUPABASE_SCHEMA.md)) or `python scripts/setup_database.py`.

---

## Verification & Evaluation

```bash
ruff check backend scripts tests
python -m compileall -q backend scripts tests
pytest -q                                 # 194 hermetic tests (no live network / .env)
python scripts/smoke_routes.py            # 4-config route & error-contract smoke tests
python scripts/verify_all.py              # 7-section audit (add --live with real API keys)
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
- **Evaluation Results:** [docs/EVALUATION.md](docs/EVALUATION.md) — `baseline` (`20/21`, `95.2%`) & `structured` (`19/21`, `90.5%`) live evals, per-tier breakdown, and live Supabase Section 5 E2E (`22/22`)
- **Environment & Rotation:** [ENV_SETUP.md](ENV_SETUP.md) · [docs/KEY_ROTATION.md](docs/KEY_ROTATION.md)
