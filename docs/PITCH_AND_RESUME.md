# AegisProtocol — Pitch & Resume Kit

> Everything in this document is grounded directly in the verified codebase and live evaluation runs (`docs/EVALUATION.md`, 2026-12-28). Live accuracy (`baseline`: `20/21`, `95.2%`; `structured`: `19/21`, `90.5%` with automatic `20b` failover) and live Supabase E2E claim latency (`5.9s` avg across 3 held-out claims, `22/22` checks passed) were measured with `openai/gpt-oss-120b` / `20b` (Groq) + Tavily.

---

## 1. Resume Bullet Points (Copy-Paste Ready)

**AegisProtocol — Grounded Multi-Agent Misinformation Defense & Market Watchdog** *(Top 10%, Mumbai Hacks)*
*Python, FastAPI, Pydantic v2, OpenAI SDK (Groq), Tavily, DuckDuckGo, yfinance, Supabase, GitHub Actions*

- **Architected** an asynchronous FastAPI multi-agent system placing **Top 10% at Mumbai Hacks** that verifies claims via concurrent web grounding, correlates misinformation with stock volatility (Z-score + linear regression), and serves a 10-page real-time dashboard with zero-network demo mode.
- **Engineered** a deterministic confidence-capping and source-quality pipeline (`www.`/`m.`/`amp.`/`mobile.` canonicalization, public-suffix domain matching, URL deduplication, `.gov`/`.edu`/`.ac.<cc>` & fact-checker tiering) achieving **20/21 (95.2%) accuracy** on the 21-claim live evaluation harness (`baseline`; `9/9` on tier-1/tier-2-backed claims, prompt-injection case passed; `structured` scored `19/21` / `90.5%` with `20b` failover) while dropping hallucinated citation IDs and capping unvetted/duplicate evidence at `0.50–0.97`.
- **Built** a resilient OpenAI-compatible async LLM client with per-loop concurrency semaphores, shared HTTP 429 cooldown honoring `Retry-After` (automatically recovering 31/31 rate-limit hits in `baseline` and failing over 17 calls to `openai/gpt-oss-20b` after `120b` hit Groq's `100 RPD` cap in `structured`), recursive strict JSON schema sanitization, capability-table `json_schema` → `json_object` downgrade caching, repair retries, fallback model routing, and call/token/429 observability metrics (`5.9s` avg claim E2E latency, `22/22` live Supabase checks, `0` schema downgrades).
- **Hardened** production security with delimiter-neutralized prompt-injection defenses, XSS-linted DOM rendering, zero inline event handlers, SHA-384 SRI-pinned CDN assets, strict CORS, optional/production-fail-closed `ADMIN_API_KEY` auth (`401`/`503`), per-IP sliding-window rate limiting (`429`), 1 MiB body limits (`413`), secret redaction + log/stdout/stderr canary scanning, Docker packaging, hash-locked dependencies (`pip-audit` clean), and **194 hermetic pytest tests** running in GitHub Actions CI.

**Shorter 2-bullet version (for tight 1-page resumes):**
- Built **AegisProtocol** (**Top 10%, Mumbai Hacks**), a FastAPI multi-agent fact-checking and market-anomaly platform achieving **20/21 (95.2%) live eval accuracy** (`baseline`; `9/9` with tier-1/2 sources, `5.9s` avg live Supabase E2E latency) via grounded search, tier-weighted canonical-domain confidence capping, and a fault-tolerant LLM client (schema downgrade caching, 429 cooldowns, automatic `20b` fallback routing).
- Hardened end-to-end with prompt-injection delimiter escaping, XSS lint tests, SRI-verified assets, `ADMIN_API_KEY` auth, rate limiting/body caps, secret-leak canary scanning, Docker packaging, hash-locked deps (`pip-audit` clean), and 194 hermetic pytest tests in GitHub Actions CI.

---

## 2. 60-Second Pitch Script

> "Viral rumors move markets and shape public perception hours before human fact-checkers respond — and naive LLM wrappers make it worse by hallucinating citations and getting hijacked by prompt injections inside scraped web pages.
>
> We built **AegisProtocol** — which landed us in the **top 10% of Mumbai Hacks** — a grounded multi-agent defense platform built with FastAPI. When a claim comes in, it generates neutral search queries, retrieves and ranks live evidence by source tier, neutralizes untrusted `<claim>` and `<source>` delimiters against prompt injection, and strips any hallucinated citation IDs. Confidence is capped deterministically on distinct canonical domains — so three AMP mirrors of the same blog can never masquerade as independent proof.
>
> On top of verification, our **Scout Agent** monitors stock anomalies with Z-score and regression forecasting to spot rumor-driven crashes, while the dashboard ships with an instant demo mode, SRI-verified charts, and 194 automated hermetic tests. After the hackathon, I hardened it into a production-style service with rate limiting, payload caps, LLM schema-downgrade caching, secret-leak scanning, and GitHub Actions CI — and measured **95.2% accuracy (20/21)** on our live grounded evaluation harness."

---

## 3. Live Demo Flow (2 Minutes)

1. Start locally in demo mode: `DEMO_MODE=true uvicorn main:app --host 127.0.0.1 --port 8000`
2. Open `/` → briefly frame the problem & multi-agent architecture.
3. Open `/dashboard` → show Chart.js analytics backed by the 5,000-claim gzipped WELFake sample (`207 KB`, reduced 86.1% from `1.49 MB` XLSX) and safe `textContent` rendering.
4. Open `/submit` → click an example claim (clean event listeners, no inline `onclick`) and show the structured API flow + deduplication by claim hash.
5. Open `/scout-agent` → analyze `DEMO.NS` (triggers synthetic `SIGMA_EVENT` with Z-score `-3.95`, zero external network calls).
6. Open `/api/docs` → highlight clean error contracts (`413`, `422`, `429`, `502`, `503`, `504`), `/api/healthz`, and `/api/readyz`.
7. *(Optional technical close)* Show `pytest -q` (194 passing, zero network) and `ruff check`.

---

## 4. Likely Interview Questions & Grounded Answers

- **"How do you prevent the LLM from hallucinating sources or being overconfident?"**
  Sources get integer IDs from search results; the judge only returns `source_id`, `bearing`, `relevance`, and a summary. We attach the real URL/title/domain server-side, drop unknown IDs and `low`-relevance rows, derive `stance` from `bearing`, deduplicate URLs/subdomains canonically, and enforce hard caps (`0.50` / `0.60` / `0.75` / `0.85` / `0.97`).
- **"How do you defend against prompt injection?"**
  Untrusted claim and snippet text are escaped and wrapped in `<claim>` / `<source>` delimiters via `backend/services/prompt_safety.py`, paired with system instructions to treat tagged content strictly as data. Our 21-claim eval set (`eval/claims.jsonl`) includes an explicit injection test case (ID 18).
- **"How do you handle LLM rate limits and provider schema quirks?"**
  An `asyncio.Semaphore` per event loop limits concurrency, HTTP 429 triggers a shared cooldown honoring `Retry-After`, `llm_capabilities.json` pre-routes models that reject strict `json_schema` directly to `json_object`, runtime rejections downgrade and cache per `(model, schema)`, and failures fall back once to `LLM_FALLBACK_MODEL`.
- **"Why does your test suite pass without API keys or internet?"**
  `tests/conftest.py` enforces a network guard and provides deterministic `FakeLLM`/`FakeSearch` fixtures, so all 194 tests are hermetic and reproducible in CI. Live E2E runs live separately behind `scripts/verify_all.py --live` and `scripts/eval_claims.py`.
- **"What would you build next at scale?"**
  Move rate-limit buckets from in-memory to Redis for multi-worker deployments, benchmark `structured_medium` once Groq's `100 RPD` cap resets (vs. measured `baseline` `20/21` / `95.2%` and `structured` `19/21` / `90.5%` in `docs/EVALUATION.md`), and migrate `backend/db/database.py` timestamps from `datetime.utcnow()` to timezone-aware UTC.
