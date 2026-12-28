# AegisProtocol — Pitch & Resume Kit

> Verified codebase capabilities are grounded in the repository and automated checks (`python -m pytest -q`, `python scripts/smoke_routes.py`, `python scripts/verify_all.py --sections 1,2,3,4,6,7`, `ruff check backend scripts tests`). Live accuracy, latency, and quota numbers are marked `TODO: fill from a local run on the pinned set` (`docs/EVALUATION.md`).

> **Limitations:** The evaluation set (`eval/claims.jsonl`) is a small hand-labelled development set (21 claims). Prompts were developed while looking at earlier dev claims, so any measured accuracy is optimistic. Live runs are affected by free-tier provider limits (rate limits, daily request caps, and `Retry-After` waits) and web-search drift. Do not put an accuracy number on a resume unless it names the set size and explicitly states it is a development set.

---

## 1. Resume Bullet Points (Copy-Paste Ready)

**AegisProtocol — Grounded Multi-Agent Misinformation Defense & Market Watchdog** *(Top 10%, Mumbai Hacks)*
*Python, FastAPI, Pydantic v2, OpenAI SDK (Groq-compatible), Tavily, DuckDuckGo, yfinance, Supabase, GitHub Actions*

- **Architected** an asynchronous FastAPI multi-agent system placing **Top 10% at Mumbai Hacks** that verifies claims via concurrent web grounding, correlates misinformation with stock volatility (Z-score + linear regression), and serves a 10-page real-time dashboard with zero-network demo mode.
- **Engineered** a deterministic confidence-capping and source-quality pipeline (`www.`/`m.`/`amp.`/`mobile.` canonicalization, public-suffix domain matching, URL deduplication, `.gov`/`.edu`/`.ac.<cc>` & fact-checker tiering) that drops hallucinated citation IDs and caps unvetted/duplicate evidence at `0.50–0.97` (live pinned 21-claim dev-set accuracy: **TODO: fill from a local run on the pinned set**).
- **Built** a resilient OpenAI-compatible async LLM client with per-loop concurrency semaphores, shared HTTP 429 cooldown honoring `Retry-After`, UTC-day call budget (`LLM_DAILY_CALL_BUDGET`, `503 llm_budget_exhausted`), fast-fail on long `Retry-After` waits, recursive strict JSON schema sanitization, capability-table `json_schema` → `json_object` downgrade caching, repair retries, fallback model routing, and call/token/429 observability metrics (live latency/quota: **TODO: fill from a local run on the pinned set**).
- **Hardened** production security with delimiter-neutralized prompt-injection defenses, XSS-linted DOM rendering, zero inline event handlers or inline `<script>` blocks, SHA-384 SRI-pinned Chart.js, strict CSP (no `'unsafe-inline'` in `script-src`), `TrustedHostMiddleware`, strict CORS, optional/production-fail-closed `ADMIN_API_KEY` auth (`401`/`503`), tiered per-IP rate limiting + daily claim quota (`429`), 64 KiB body limit (`413`), JSON-only `POST` enforcement (`415`), `ENABLE_DOCS` toggle, HSTS in production, secret redaction + log/stdout/stderr canary scanning, `gitleaks` pre-commit hook, Docker packaging, hash-locked dependencies (`pip-audit` clean), and a hermetic `pytest` suite (`python -m pytest -q`) in GitHub Actions CI.

**Shorter 2-bullet version (for tight 1-page resumes):**
- Built **AegisProtocol** (**Top 10%, Mumbai Hacks**), a FastAPI multi-agent fact-checking and market-anomaly platform with grounded search, tier-weighted canonical-domain confidence capping, and a fault-tolerant OpenAI-compatible LLM client (UTC daily budget, fast-fail 429 handling, schema downgrade caching, fallback routing); pinned 21-claim dev-set accuracy/latency: **TODO: fill from a local run on the pinned set**.
- Hardened end-to-end with prompt-injection delimiter escaping, zero inline handlers/scripts, strict CSP + HSTS, SRI-verified Chart.js, `TrustedHostMiddleware`, `ADMIN_API_KEY` auth, tiered rate limits + daily claim quota, 64 KiB body/JSON-type limits, `gitleaks` pre-commit, Docker packaging, hash-locked deps, and a hermetic `pytest` suite in GitHub Actions CI.

---

## 2. 60-Second Pitch Script

> "Viral rumors move markets and shape public perception hours before human fact-checkers respond — and naive LLM wrappers make it worse by hallucinating citations and getting hijacked by prompt injections inside scraped web pages.
>
> We built **AegisProtocol** — which landed us in the **top 10% of Mumbai Hacks** — a grounded multi-agent defense platform built with FastAPI. When a claim comes in, it generates neutral search queries, retrieves and ranks live evidence by source tier, neutralizes untrusted `<claim>` and `<source>` delimiters against prompt injection, and strips any hallucinated citation IDs. Confidence is capped deterministically on distinct canonical domains — so three AMP mirrors of the same blog can never masquerade as independent proof.
>
> On top of verification, our **Scout Agent** monitors stock anomalies with Z-score and regression forecasting to spot rumor-driven crashes, while the dashboard ships with an instant demo mode, externalized JS with strict CSP, SRI-verified charts, and a hermetic automated test suite (`python -m pytest -q`). After the hackathon, I hardened it into a production-style service with tiered rate limits, daily quotas, LLM call budgets, `gitleaks` scanning, and GitHub Actions CI."

---

## 3. Live Demo Flow (2 Minutes)

1. Start locally in demo mode: `DEMO_MODE=true uvicorn main:app --host 127.0.0.1 --port 8000`
2. Open `/` → briefly frame the problem & multi-agent architecture.
3. Open `/dashboard` → show Chart.js analytics backed by the gzipped WELFake sample (`backend/data/dashboard_sample.jsonl.gz`, 5,000 claims) and safe `textContent` rendering.
4. Open `/submit` → click an example claim (externalized JS, no inline handlers/scripts) and show deduplication by claim hash.
5. Open `/scout-agent` → analyze `DEMO.NS` (synthetic `SIGMA_EVENT` demo data, zero external network calls).
6. Open `/api/docs` (toggleable via `ENABLE_DOCS`) → highlight clean error contracts (`413`, `415`, `422`, `429`, `502`, `503`, `504`), `/api/healthz`, and `/api/readyz` (including `llm_daily_budget`).
7. *(Optional technical close)* Show `python -m pytest -q` and `ruff check backend scripts tests`.

---

## 4. Likely Interview Questions & Grounded Answers

- **"How do you prevent the LLM from hallucinating sources or being overconfident?"**
  Sources get integer IDs from search results; the judge only returns `source_id`, `bearing`, `relevance`, and a summary. Real URL/title/domain are attached server-side, unknown IDs and `low`-relevance rows are dropped, `stance` is derived from `bearing`, URLs/subdomains are deduplicated canonically, and hard caps (`0.50` / `0.60` / `0.75` / `0.85` / `0.97`) are enforced.
- **"How do you defend against prompt injection?"**
  Untrusted claim and snippet text are escaped and wrapped in `<claim>` / `<source>` delimiters via `backend/services/prompt_safety.py`, paired with system instructions to treat tagged content strictly as data. The pinned 21-claim dev set (`eval/claims.jsonl`) includes two injection cases (IDs 20 and 21).
- **"How do you handle LLM rate limits and provider schema quirks?"**
  An `asyncio.Semaphore` per event loop limits concurrency, HTTP 429 triggers a shared cooldown honoring `Retry-After`, user-facing calls fail fast when `Retry-After` exceeds `LLM_MAX_WAIT_SECONDS`, `LLM_DAILY_CALL_BUDGET` caps daily UTC spend (`503 llm_budget_exhausted`), `llm_capabilities.json` pre-routes models rejecting strict `json_schema` directly to `json_object`, runtime rejections downgrade and cache per `(model, schema)`, and transient failures fall back once to `LLM_FALLBACK_MODEL`.
- **"Why does your test suite pass without API keys or internet?"**
  `tests/conftest.py` enforces a network guard, ignores developer `.env`, resets rate-limit buckets per test, and provides deterministic `FakeLLM`/`FakeSearch` fixtures. Live E2E runs live separately behind `scripts/verify_all.py --sections 5 --live` and `scripts/eval_claims.py`.
- **"What would you build next at scale?"**
  Move rate-limit buckets, daily claim quotas, and LLM daily budget counters from in-memory to Redis for multi-worker deployments, run a larger held-out evaluation benchmark (keeping `baseline` as the default judge variant), and refactor remaining inline `style=""` attributes so `style-src` can drop `'unsafe-inline'`.
