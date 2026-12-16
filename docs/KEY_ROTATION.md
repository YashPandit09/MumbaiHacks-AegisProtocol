# Key Rotation Guide

This document describes the rotation order for each API key and secret used by
Aegis Protocol. Follow this order to rotate keys with zero downtime.

## General Rotation Procedure

For every key:

1. **Create new key** in the provider console.
2. **Update `.env`** locally and host environment variables on the deployment platform.
3. **Verify** with `python scripts/check_env.py --live`.
4. **Restart** the application to pick up new values.
5. **Revoke old key** in the provider console after confirming the new key works.

---

## 1. LLM_API_KEY (Groq or OpenAI-compatible)

**Provider:** Groq (https://console.groq.com/keys) or any OpenAI-compatible LLM provider

**Rotation order:**

1. Create a new API key in the provider console.
2. Add it as `LLM_API_KEY` in `.env` and host env vars.
3. Run `check_env.py --live` to verify the new key works.
4. Deploy/restart. The app uses the single `LLM_API_KEY` value.
5. Revoke the old key in the provider console.

**Fallback:** If the LLM key fails and `DEMO_MODE=false`, affected routes return
HTTP 503 with `{"code": "llm_not_configured"}`. The app does not crash.

---

## 2. TAVILY_API_KEY

**Provider:** Tavily Search (https://app.tavily.com/)

**Used by:** Web search for evidence gathering when `SEARCH_PROVIDER=tavily`.

**Rotation order:**

1. Create a new Tavily API key in the Tavily dashboard.
2. Update `TAVILY_API_KEY` in `.env` and host env vars.
3. Run `check_env.py --live`.
4. Restart the app.
5. Revoke the old key in the Tavily dashboard.

**Fallback:** If not configured and `SEARCH_PROVIDER=tavily`, the system falls
back to DuckDuckGo search automatically (unofficial, rate-limited).

---

## 3. APIFY_TOKEN

**Provider:** Apify (https://console.apify.com)

**Used by:** Trending Agent Instagram scraping and Personal Watch Agent Twitter search.

**Rotation order:**

1. Create a new Apify API token in Apify Console → Settings → Integrations.
2. Update `APIFY_TOKEN` in `.env` and host env vars.
3. Run `check_env.py --live`.
4. Restart the app.
5. Revoke the old token in Apify Console.

**Fallback:** If not configured, Instagram/Twitter scraping is skipped. Web search
and Google News RSS still work. The app is fully functional.

---

## 4. SUPABASE_URL / SUPABASE_SERVICE_ROLE_KEY

**Provider:** Supabase (https://supabase.com)

**Note:** Database settings are handled in a separate step. See `SUPABASE_SCHEMA.md`.

**Rotation order:**

1. Generate a new service role key in Supabase → Settings → API.
2. Update `SUPABASE_SERVICE_ROLE_KEY` (and URL if project changed) in `.env` and host env vars.
3. Run `check_env.py --live`.
4. Restart the app.
5. Revoke the old key in Supabase.

**Fallback:** If not configured, the app runs with in-memory storage only. Data is
lost on restart.

---

## 5. TWILIO_ACCOUNT_SID / TWILIO_AUTH_TOKEN / TWILIO_PHONE_NUMBER

**Provider:** Twilio (https://www.twilio.com)

**Used by:** Personal Watch Agent WhatsApp/SMS alerts.

**Rotation order:**

1. Create new credentials in Twilio Console.
2. Update all three variables in `.env` and host env vars.
3. Run `check_env.py --live`.
4. Restart the app.
5. Revoke the old credentials in Twilio Console.

**Fallback:** If not configured, security alerts are not sent. The app still works.

---

## 6. ADMIN_API_KEY

**Provider:** Self-generated (any strong random string, e.g. `openssl rand -hex 32`)

**Used by:** Will protect write/expensive endpoints in a future security-hardening step.
Currently optional — not enforced anywhere.

**Rotation order:**

1. Generate a new key: `openssl rand -hex 32`
2. Update `ADMIN_API_KEY` in `.env` and host env vars.
3. Run `check_env.py --live`.
4. Restart the app.
5. Revoke/destroy the old key.

---

## 7. LLM_MODEL / LLM_FALLBACK_MODEL / SEARCH_PROVIDER

**Provider:** N/A (configuration values, not secrets)

**Rotation:** Not secrets — update values in `.env` and restart if you want to
switch models or search providers.

---

## Emergency Revocation

If you suspect a key is compromised:

1. Revoke the key immediately in the provider console.
2. Update `.env` and host env vars to remove or replace it.
3. Restart the app.
4. Run `check_env.py --live` to confirm the remaining keys work.

If the LLM key is revoked and `DEMO_MODE=false`, the app degrades gracefully:
- `POST /claims/submit` → 503 `llm_not_configured`
- `POST /trending/scan` → 503 `llm_not_configured`
- `POST /defense/generate` → 503 `llm_not_configured`
- `POST /personal/scan` → 503 `llm_not_configured`

Set `DEMO_MODE=true` temporarily to return labeled demo data while you obtain new keys.
