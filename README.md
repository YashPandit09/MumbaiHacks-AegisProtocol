# Aegis Enterprise — Multi-Agent Misinformation Detection & Financial Watchdog

A FastAPI and Google Gemini multi-agent system designed to ingest claims, gather web and news evidence, evaluate veracity with confidence scoring, correlate viral misinformation with stock-market anomalies, and persist claims, evidence, and response measures in Supabase (PostgreSQL).

---

## Tech Stack

- **Backend & API:** Python, FastAPI, Uvicorn, Pydantic
- **AI & Agents:** Google Gemini (`google-generativeai`) across `ClaimIngestionAgent`, `ResearchAgent`, `InvestigatorAgent`, `CoordinatorAgent`, `ScoutAgent`, `TrendingAgent`, and `PersonalAgent`
- **Database:** Supabase (PostgreSQL) via `supabase` Python client (with in-memory fallback when credentials are absent)
- **Data & Integrations:** `pandas`, `numpy`, `requests`, `aiohttp`, `feedparser`, `beautifulsoup4`, `duckduckgo-search`, `apify-client`, `pytrends`, `twilio`, `yfinance`
- **Frontend:** Static HTML, CSS, and JavaScript served by FastAPI (`frontend/`)

---

## Setup & Local Development

### 1. Prerequisites
- Python 3.10+
- A Supabase project (optional; runs with in-memory fallback if omitted)
- Google Gemini API key

### 2. Setting up keys

Copy `.env.example` to `.env` and fill in values:

```bash
cp .env.example .env
```

Then edit `.env` and replace each `your-...-here-replace-me` placeholder with a real key.

| Variable | Purpose | Required | How to get |
|---|---|---|---|
| `GEMINI_API_KEY` | Google Gemini AI for claim verification | Yes (unless DEMO_MODE) | https://aistudio.google.com/app/apikey |
| `GEMINI_API_KEY_1` / `_2` | Fallback Gemini keys | No | Same as above |
| `ADMIN_API_KEY` | Admin key for Scout stock analysis | Yes (unless DEMO_MODE) | Generate: `openssl rand -hex 32` |
| `APIFY_TOKEN` | Apify scraping (Instagram/Twitter) | No | https://console.apify.com/ |
| `SUPABASE_URL` / `SUPABASE_SERVICE_ROLE_KEY` | Database persistence | No | Supabase → Settings → API |
| `TWILIO_*` | WhatsApp/SMS alerts | No | https://www.twilio.com/ |
| `ALLOWED_ORIGINS` | CORS origins | No | Default: `http://localhost:8000` |
| `DEMO_MODE` | Return labeled demo data instead of requiring keys | No | `true` or `false` |

`.env` is gitignored — never commit real keys. See `docs/KEY_ROTATION.md` for rotation instructions.

### 3. Install Dependencies
```bash
git clone https://github.com/Shaunakrane914/Hacks.git
cd Hacks
pip install -r requirements.txt
```

### 3. Configure Environment Variables
Create a `.env` file at the repository root (see `ENV_SETUP.md`):
```env
GEMINI_API_KEY=your_gemini_api_key
SUPABASE_URL=your_supabase_project_url
SUPABASE_SERVICE_ROLE_KEY=your_supabase_service_role_key
```

### 4. Initialize Database Tables (Supabase)
Create the schema from `SUPABASE_SCHEMA.md` / `backend/setup_aegis_db.sql` in your Supabase SQL Editor (or run `python setup_database.py`).

### 5. Run the Application
```bash
uvicorn main:app --host 127.0.0.1 --port 8000 --reload
```

Open `http://127.0.0.1:8000` for the web UI, `http://127.0.0.1:8000/dashboard` for the claims feed, and `http://127.0.0.1:8000/docs` for interactive OpenAPI docs.

---

## Screenshots / Demo

- **Live Demo:** `[Add deployed demo URL or walkthrough video here]`
- **Screenshots:** `[Add screenshots of Home, Claims Dashboard, Scout Agent, and Trending Agent views here]`
