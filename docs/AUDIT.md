# Aegis Protocol — Production Hardening Audit

**Branch:** `prod-hardening` (off `main`)  
**Date:** 2026-12-15  
**Environment:** Windows, PowerShell, Python 3.12.5 venv  
**Scope:** Safe baseline + verified audit. No feature refactors performed.

---

## 1. Secrets

### Search performed
- Working tree grep for `AIza`, `eyJ`, `supabase.co`, `api_key`, `SERVICE_ROLE`, `GEMINI_API_KEY`, `YF_API_KEY`, `APIFY_TOKEN`, `TWILIO` across `*.py,*.md,*.txt,*.json,*.html,*.js,*.env`.
- `git log -p -S "AIza"` across all history — **no hits**.
- `git log -p -S "SERVICE_ROLE"` — one hit in commit `097c402` (`ENV_SETUP.md`), but it is placeholder documentation (`YOUR_SERVICE_ROLE_KEY`), **not a real secret**.

### Result
**No committed secrets found.** No real API keys, Supabase URLs/service-role keys, or Gemini keys exist in the working tree or git history.

### .env status
- A `.env` file exists (831 bytes) but **all values are empty** (e.g. `GEMINI_API_KEY=`). It contains no secrets.
- `.env` is **gitignored** (`git check-ignore -v .env` → `.gitignore:2:.env`) and **not tracked** (`git ls-files | findstr .env` → empty).
- `.env` is safe to leave untracked; populate locally before running with live integrations.

---

## 2. Startup Behaviour Without API Keys

The app was started with `GEMINI_API_KEY`, `SUPABASE_URL`, `SUPABASE_SERVICE_ROLE_KEY` all unset/empty, then `uvicorn main:app --port 8000`.

**Result: The app does NOT crash. It starts in degraded/demo mode.**

Startup log highlights:
```
WARNING:backend.agents.scout_agent:YF_API_KEY not found in environment variables
WARNING:backend.agents.trending_agent:APIFY_TOKEN missing - paparazzi fetches will be skipped.
WARNING:backend.db.database:[Database] Supabase credentials not found in environment variables
WARNING:backend.db.database:[Database] Set SUPABASE_URL and SUPABASE_SERVICE_ROLE_KEY
INFO:backend.main:[FastAPI] Application initialized with Supabase database
INFO:     Uvicorn running on http://127.0.0.1:8000 (Press CTRL+C to quit)
```

Other warnings observed:
- `coordinator_agent.py:16`: `FutureWarning` — `google.generativeai` package support has ended; migrate to `google.genai`.
- `genai.configure(api_key=os.getenv("GEMINI_API_KEY"))` is called at module import in `coordinator_agent.py` with no key — does not raise at import, but generation will fail at call time.

**Endpoints verified without keys:**
| Request | Status | Body (first 200 chars) |
|---|---|---|
| `GET /api/healthz` | 200 | `{"status":"ok"}` |
| `GET /api/dashboard/claims` | 200 | 15 claims from `dashboard_sample.jsonl.gz` |
| `GET /` | 200 | `index.html` (homepage) |
| `GET /dashboard` | 200 | `dashboard.html` |
| `POST /api/claims/submit` | 200 | `{"claim_id":"...","status":"pending","is_new":true}` |

**Caveat:** The background `claim_worker` for `POST /claims/submit` fails when it instantiates `ResearchAgent()` (see bug 3c). The claim is inserted as `pending` then marked `failed`. The HTTP submit itself still returns 200.

---

## 3. Verified Routes Table

The root `main.py` mounts `backend.main.app` at `/api`. Routes registered **without** an `/api/` prefix in `backend/main.py` resolve correctly under `/api/...`. Routes registered **with** an `/api/` prefix break (double-prefixed to `/api/api/...`).

| Method | Path in `backend/main.py` | Final URL (mounted at /api) | Works? | Notes |
|---|---|---|---|---|
| GET | `/healthz` | `/api/healthz` | ✅ 200 | |
| GET | `/dashboard/claims` | `/api/dashboard/claims` | ✅ 200 | |
| GET | `/` | `/api/` | ✅ 200 | homepage served by root main.py too |
| GET | `/dashboard` | `/api/dashboard` | ✅ 200 | dashboard served by root main.py too |
| POST | `/claims/submit` | `/api/claims/submit` | ✅ 200 | background worker fails without Gemini key |
| GET | `/claims/{claim_id}` | `/api/claims/{id}` | ✅ (code path) | untested without a valid id |
| GET | `/war-room/signals` | `/api/war-room/signals` | ✅ (code path) | returns empty without Supabase |
| GET | `/feed/live` | `/api/feed/live` | ✅ (code path) | returns empty without Supabase |
| POST | `/deploy-response` | `/api/deploy-response` | ✅ (code path) | 503 without Supabase |
| POST | `/scout/analyze` | `/api/scout/analyze` | ✅ (code path) | degraded without YF_API_KEY |
| GET | `/dashboard/debug` | `/api/dashboard/debug` | ✅ (code path) | |
| POST | `/explain-claim` | `/api/explain-claim` | ✅ (code path) | needs Gemini key |
| GET | `/api/dashboard/claims` | `/api/api/dashboard/claims` | ❌ 404 | **double-prefixed (bug 3a)** |
| POST | `/api/trending/scan` | `/api/api/trending/scan` | ❌ 404 | **double-prefixed (bug 3a)** |
| POST | `/api/defense/generate` | `/api/api/defense/generate` | ❌ 404 | **double-prefixed (bug 3a)** |
| GET | `/api/trending-news` | `/api/api/trending-news` | ❌ 404 | **double-prefixed (bug 3a)** |
| POST | `/api/personal/scan` | `/api/api/personal/scan` | ❌ 404 | **double-prefixed (bug 3a)** |

---

## 4. Suspected Bugs — Verified

### 3a) Route prefix collision — CONFIRMED

**Evidence:** `backend/main.py` registers 5 routes that already begin with `/api/`:
1. `@app.get("/api/dashboard/claims")`
2. `@app.post("/api/trending/scan")` (line 394)
3. `@app.post("/api/defense/generate")` (line 417)
4. `@app.get("/api/trending-news")` (line 714)
5. `@app.post("/api/personal/scan")` (line 947)

Since root `main.py` mounts `backend.main.app` at `/api`, these resolve to `/api/api/...`.

**Live test:**
- `GET /api/trending/scan` → **404 Not Found**
- `GET /api/api/trending/scan` → **405 Method Not Allowed** (route exists at double-prefixed URL; GET is wrong method for a POST route)
- `GET /api/healthz` → **200** (no `/api/` prefix in code, so it mounts correctly)

`ENDPOINTS_MAP.md` documents these as `/api/trending/scan` etc., which is incorrect for the mounted setup.

---

### 3b) Duplicate route definitions — CONFIRMED

`backend/main.py` defines every route block twice. The second definition wins (FastAPI registers the last one); the first is dead code.

| Route | Line 1 | Line 2 |
|---|---|---|
| `@app.get("/api/dashboard/claims")` | 68 | 502 |
| `@app.get("/dashboard")` | 119 | 981 |
| `@app.get("/agents")` | 125 | 987 |
| `@app.get("/about")` | 131 | 992 |
| `@app.get("/submit")` | 137 | 997 |
| `@app.get("/trending-agent")` | 149 | 1002 |
| `@app.get("/scout-agent")` | 155 | 1007 |
| `@app.get("/")` | 253 | 975 |
| `@app.get("/dashboard.css")` | 56 | 1026 |
| `@app.get("/dashboard.js")` | 60 | 1031 |

The file is structurally duplicated: lines ~66–174 and ~492–1035 are near-identical copies.

---

### 3c) ResearchAgent/InvestigatorAgent ValueError when GEMINI_API_KEY missing — CONFIRMED (call time), REFUTED (startup time)

- **Startup:** `REFUTED`. Importing `backend.main` does not instantiate `ResearchAgent`/`InvestigatorAgent`; they are lazy-loaded via `get_research_agent()`/`get_investigator_agent()`. The app starts fine without keys.
- **Call time:** `CONFIRMED`. `ResearchAgent.__init__` raises `ValueError` when no key is present.

**Live traceback captured** (claim `The moon is made of green cheese`, no Gemini key):
```
ERROR:backend.workers.claim_worker:[ClaimWorker] [6b880193-...] PROCESSING FAILED
ERROR:backend.workers.claim_worker:[ClaimWorker] [6b880193-...] Exception: [ResearchAgent] No API key found. Set GEMINI_API_KEY_1, GEMINI_API_KEY_2 or GEMINI_API_KEY
ERROR:backend.workers.claim_worker:Traceback (most recent call last):
  File "claim_worker.py", line 65, in process_claim
    research_agent = ResearchAgent()
  File "research_agent.py", line 71, in __init__
    raise ValueError(
ValueError: [ResearchAgent] No API key found. Set GEMINI_API_KEY_1, GEMINI_API_KEY_2 or GEMINI_API_KEY
```

**Cascading secondary bug (CONFIRMED):** The `except` block in `claim_worker.py` (lines 145–148) does:
```python
from backend.db.database import supabase
supabase.table("claims").update({...}).eq("id", claim_id).execute()
```
When Supabase is not configured, `supabase is None`, so this throws **`'NoneType' object has no attribute 'table'`**, masking the original error. Observed in logs:
```
ERROR:backend.workers.claim_worker:[ClaimWorker] [6b880193-...] Failed to update error status: 'NoneType' object has no attribute 'table'
```

`InvestigatorAgent.__init__` has the same `ValueError` pattern (line 68–71).

---

### 3d) `genai.configure()` called globally with round-robin keys in `intelligence.py` — CONFIRMED

**Evidence** (`backend/services/intelligence.py`):
- Lines 15–26: loads `GEMINI_API_KEY`, `GEMINI_API_KEY_1`, `GEMINI_API_KEY_2` into a module-level `GEMINI_KEYS` list.
- Lines 29–38: module-level `_key_index = 0` and `get_next_api_key()` mutates it (round-robin).
- Lines 64, 147, 186: `genai.configure(api_key=api_key)` is called per-request against the **global** SDK state.

**Issue:** `genai.configure()` mutates global state; the round-robin counter `_key_index` is a module-level mutable global. Under concurrent requests (uvicorn with multiple workers or async concurrency) this is **not thread-safe** — keys can be skipped, duplicated, or race. `coordinator_agent.py` line 29 also calls `genai.configure(api_key=os.getenv("GEMINI_API_KEY"))` at import time, conflicting with the round-robin scheme.

---

### 3e) `claim_worker.py` stores only one evidence item per claim — CONFIRMED

**Evidence** (`backend/workers/claim_worker.py`, lines 88–116):
```python
# Step 7: Reduce evidence to ONLY ONE
# Pick first refuting evidence if available, else first supporting
refuting_evidence = evidence_json.get('refuting_evidence', [])
supporting_evidence = evidence_json.get('supporting_evidence', [])
selected_evidence = None
...
if refuting_evidence and len(refuting_evidence) > 0:
    selected_evidence = refuting_evidence[0]
    selected_stance = "refuting"
elif supporting_evidence and len(supporting_evidence) > 0:
    selected_evidence = supporting_evidence[0]
    selected_stance = "supporting"
else:
    selected_evidence = "No evidence available"
    selected_stance = "neutral"
# Step 8: Insert ONE evidence item into database
insert_evidence(claim_id=claim_id, source_url=None, summary=selected_evidence, stance=selected_stance)
```

The ResearchAgent returns 2–3 supporting and 2–3 refuting points, but the worker persists only the single first refuting (or supporting) point. All other evidence is discarded. `source_url` is always `None` (no URLs captured in this phase).

---

### 3f) Hardcoded `http://127.0.0.1:8000` in frontend JS — CONFIRMED

| File | Line | Code |
|---|---|---|
| `frontend/index.html` | 169 | `const API_BASE = 'http://127.0.0.1:8000';` |
| `frontend/index.html` | 237 | `const API_BASE = 'http://127.0.0.1:8000';` |
| `frontend/submit.html` | 98 | `const API_BASE = 'http://127.0.0.1:8000';` |

**NOT hardcoded** (safe): `frontend/dashboard.js` (defaults to `""`, same-origin) and `frontend/scout-agent.html` (uses `window.BACKEND_BASE` with fallback to `"/api"`).

These will break when the frontend is served from any host other than `localhost:8000` (e.g. a deployed domain). Should use `window.location.origin` or a configurable base.

---

## 5. requirements.txt Issues

All 22 packages installed successfully with no missing/unpinned failures (`pip install -r requirements.txt` → all "Requirement already satisfied").

**Notable concerns:**
- **No exact pins:** Every dependency uses `>=` (e.g. `fastapi>=0.110.0`, `pydantic>=2.7.0`). Builds are not reproducible; a future dependency release could break the app.
- **Completely unpinned:** `apify-client` and `pytrends` have no version constraint at all.
- **Transitive bloat:** `google-generativeai` pulls in `google-api-python-client`, `grpcio`, `pyiceberg`, etc. — a large dependency surface for a thin REST client.
- `python-multipart` is listed (needed for form uploads) but the app uses JSON bodies.
- `pytrends` and `apify-client` are listed in requirements but `pytrends` is not imported anywhere in the codebase (unused dependency).

---

## 6. Anything Else Notable

### File hygiene
- `backend/data/WELFake_Dataset.xlsx` removed from git (was 1,490,040 bytes). Replaced with `backend/data/dashboard_sample.jsonl.gz` (206,917 bytes, 86% smaller) for lazy dashboard loading.
- `dashboard_sample.jsonl.gz` is tracked in git; generated from the source xlsx using `scripts/build_dashboard_sample.py` (kept offline for reference).
- `.gitignore` previously had null-byte corruption on the `backend/data/*.csv` lines; rewritten cleanly in this session.
- `.gitignore` was missing `.venv/`; added.
- `__pycache__/` and `*.pyc` directories exist in the repo (untracked, gitignored).
- `FORCE_CRASH_TEST` file shows as deleted in working tree (a test artifact from the verification guide).

### Dead / unused code
- `backend/db/models.py`: SQLAlchemy `Base`, `BollywoodAsset`, `TrendingReport` defined but **never wired to an engine/session** — unused.
- `backend/main.py`: `requests` is imported only inside a function body (line ~804), not at top level.
- `pytrends` in requirements.txt but not imported anywhere.

### Schema/doc mismatch
- `SUPABASE_SCHEMA.md` documents only `claims` and `evidence` tables. It is missing `active_signals`, `verified_threats`, `deployed_measures` (which exist only in `backend/setup_aegis_db.sql`).
- `database.py` maps stance `supporting`→`support` and `refuting`→`refute` for Supabase, but `SUPABASE_SCHEMA.md` says `supporting | refuting | neutral`. Inconsistent.

### Security / production gaps
- CORS: `allow_origins=["*"]` (root main.py line 11) — too permissive for production.
- No authentication or authorization on any endpoint (submit, deploy-response, scan).
- No rate limiting.
- `debug_db.py` and `verify_agents.py` reference table names `active_signals`, `verified_threats`, `deployed_measures` that must be created manually via `setup_aegis_db.sql` in Supabase SQL Editor (PostgREST does not support DDL).

---

## 7. Files Changed in This Session (hygiene only)

- `.gitignore` — rewritten (added `.venv/`, removed null-byte corruption; `.env` already ignored)
- `.env.example` — created (all env vars the code reads, grouped Required/Optional)
- `docs/AUDIT.md` — created (this file)

No source code was modified. No fixes beyond hygiene files were applied, per the safe-baseline mandate.
