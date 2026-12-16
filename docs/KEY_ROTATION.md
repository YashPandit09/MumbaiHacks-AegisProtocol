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

## 1. GEMINI_API_KEY / GEMINI_API_KEY_1 / GEMINI_API_KEY_2

**Provider:** Google AI Studio (https://aistudio.google.com/app/apikey)

**Rotation order:**

1. Create a new Gemini API key in AI Studio.
2. Add it as `GEMINI_API_KEY_2` (next in priority), keep the old key as `GEMINI_API_KEY_1`.
3. Run `check_env.py --live` to verify the new key works.
4. Deploy/restart. The app uses `GEMINI_API_KEY_2 → GEMINI_API_KEY_1 → GEMINI_API_KEY` priority.
5. Revoke the oldest key in AI Studio.
6. Remove the revoked key from `.env` and host env vars.

**Fallback:** If all Gemini keys fail and `DEMO_MODE=false`, affected routes return
HTTP 503 with `{"code": "gemini_not_configured"}`. The app does not crash.

---

## 2. ADMIN_API_KEY

**Provider:** Self-generated (any strong random string, e.g. `openssl rand -hex 32`)

**Used by:** Scout stock analysis (`POST /scout/analyze`) when `DEMO_MODE=false`.

**Rotation order:**

1. Generate a new key: `openssl rand -hex 32`
2. Update `ADMIN_API_KEY` in `.env` and host env vars.
3. Run `check_env.py --live`.
4. Restart the app.
5. Revoke/destroy the old key.

**Fallback:** If not configured and `DEMO_MODE=false`, `/scout/analyze` returns
HTTP 503 with `{"code": "admin_not_configured"}`.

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
(DuckDuckGo) and Google News RSS still work. The app is fully functional.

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

## 6. GEMINI_MODEL

**Provider:** Google AI Studio

**Rotation:** Not a secret — update the model name in `.env` and restart if you want
to switch models (e.g., to a newer Gemini version).

---

## Emergency Revocation

If you suspect a key is compromised:

1. Revoke the key immediately in the provider console.
2. Update `.env` and host env vars to remove or replace it.
3. Restart the app.
4. Run `check_env.py --live` to confirm the remaining keys work.

If **all** Gemini keys are revoked and `DEMO_MODE=false`, the app degrades gracefully:
- `POST /claims/submit` → 503 `gemini_not_configured`
- `POST /trending/scan` → 503 `gemini_not_configured`
- `POST /defense/generate` → 503 `gemini_not_configured`
- `POST /personal/scan` → 503 `gemini_not_configured`

Set `DEMO_MODE=true` temporarily to return labeled demo data while you obtain new keys.
