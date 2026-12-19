# Aegis Enterprise — Multi-Agent Misinformation Detection & Financial Watchdog

A FastAPI multi-agent system designed to ingest claims, gather web and news evidence, evaluate veracity with confidence scoring, correlate viral misinformation with stock-market anomalies, and persist claims, evidence, and response measures in Supabase (PostgreSQL).

---

## Tech Stack

- **Backend & API:** Python, FastAPI, Uvicorn, Pydantic
- **AI & Agents:** LLM (OpenAI-compatible API, e.g. Groq) across `ClaimIngestionAgent`, `ResearchAgent`, `InvestigatorAgent`, `CoordinatorAgent`, `ScoutAgent`, `TrendingAgent`, and `PersonalAgent`
- **Database:** Supabase (PostgreSQL) via `supabase` Python client (with in-memory fallback when credentials are absent)
- **Data & Integrations:** `pandas`, `numpy`, `requests`, `aiohttp`, `feedparser`, `beautifulsoup4`, `duckduckgo-search`, `apify-client`, `pytrends`, `twilio`, `yfinance`
- **Frontend:** Static HTML, CSS, and JavaScript served by FastAPI (`frontend/`)

---

## Setup & Local Development

### 1. Prerequisites
- Python 3.10+
- A Supabase project (optional; runs with in-memory fallback if omitted)
- LLM API key (e.g. Groq)

### 2. Setting up keys

Copy `.env.example` to `.env` and fill in values:

```bash
cp .env.example .env
```

Then edit `.env` and replace each `your-...-here-replace-me` placeholder with a real key.

| Variable | Purpose | Required | How to get |
|---|---|---|---|
| `LLM_API_KEY` | LLM API key for claim verification | Yes (unless DEMO_MODE) | https://console.groq.com/keys |
| `LLM_BASE_URL` | Base URL of the LLM API | No | Default: `https://api.groq.com/openai/v1` |
| `TAVILY_API_KEY` | Tavily Search API key | No | https://app.tavily.com/ |
| `SEARCH_PROVIDER` | Search provider: tavily/duckduckgo/none | No | Default: `tavily` |
| `APIFY_TOKEN` | Apify scraping (Instagram/Twitter) | No | https://console.apify.com/ |
| `SUPABASE_URL` / `SUPABASE_SERVICE_ROLE_KEY` | Database persistence | No | Supabase → Settings → API |
| `TWILIO_*` | WhatsApp/SMS alerts | No | https://www.twilio.com/ |
| `ALLOWED_ORIGINS` | CORS origins | No | Default: `http://localhost:8000` |
| `DEMO_MODE` | Return labeled demo data instead of requiring keys | No | `true` or `false` |
| `ADMIN_API_KEY` | Admin key (optional now; required in production) | No | Generate: `openssl rand -hex 32` |

`.env` is gitignored — never commit real keys. See `docs/KEY_ROTATION.md` for rotation instructions.

### 3. Install Dependencies
```bash
git clone https://github.com/Shaunakrane914/Hacks.git
cd Hacks
pip install -r requirements.txt
# Optional (tests / audit / lockfile regeneration):
pip install -r requirements-dev.txt
```

To regenerate pinned lock files (`requirements.txt` and `requirements-dev.txt`) on Python 3.12 with `pip-tools`:

```bash
pip-compile --generate-hashes --output-file=requirements.txt requirements.in
pip-compile --allow-unsafe --generate-hashes --output-file=requirements-dev.txt requirements-dev.in
```

### 4. Initialize Database Tables (Supabase)
Create the schema from `SUPABASE_SCHEMA.md` / `backend/setup_aegis_db.sql` in your Supabase SQL Editor (or run `python scripts/setup_database.py`).

### 5. Run the Application
```bash
uvicorn main:app --host 127.0.0.1 --port 8000 --reload
```

Open `http://127.0.0.1:8000` for the web UI, `http://127.0.0.1:8000/dashboard` for the claims feed, and `http://127.0.0.1:8000/docs` for interactive OpenAPI docs.

### Dashboard dataset
The dashboard claims feed (`/api/dashboard/claims`) loads from `backend/data/dashboard_sample.jsonl.gz`, a gzip-compressed JSONL sample of the WELFake dataset (5000 claims, ~207 KB). This replaced the 1.49 MB `WELFake_Dataset.xlsx` to reduce repo size and load time. The sample is loaded lazily and cached for 60 seconds. Source label is preserved as `"WELFake dataset (sample)"`.

---

## Screenshots / Demo

- **Live Demo:** `[Add deployed demo URL or walkthrough video here]`
- **Screenshots:** `[Add screenshots of Home, Claims Dashboard, Scout Agent, and Trending Agent views here]`
