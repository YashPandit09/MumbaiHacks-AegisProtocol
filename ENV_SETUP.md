# Environment Variables Setup Guide

This guide will help you set up all the required API keys for the Aegis Protocol system.

## Required API Keys

### 1. LLM API Key (Required for AI verification)

**What it's for:** Powers the AI agents for claim verification, analysis, and crisis response generation

**How to get it:**
1. Visit https://console.groq.com/keys (Groq) or your preferred OpenAI-compatible LLM provider
2. Sign in with your account
3. Click "Create API Key"
4. Copy the key

**Where to add it:**
```env
LLM_BASE_URL=https://api.groq.com/openai/v1
LLM_API_KEY=YOUR_KEY_HERE
LLM_MODEL=openai/gpt-oss-120b
LLM_FALLBACK_MODEL=openai/gpt-oss-20b
LLM_JSON_MODE=json_schema
LLM_REASONING_EFFORT=low
```

**Cost:** Free tier available (rate limits apply)

---

### 2. Search Provider (Optional)

**What it's for:** Web search for evidence gathering during claim verification

**Options:**
- `tavily` (default): Requires TAVILY_API_KEY — get one at https://app.tavily.com/
- `duckduckgo`: No key required, but unofficial/best-effort (rate limits possible)
- `none`: No search, returns empty results

**Where to add it:**
```env
SEARCH_PROVIDER=tavily
TAVILY_API_KEY=YOUR_KEY_HERE
```

**Note:** If SEARCH_PROVIDER=tavily but no key is set, the system falls back to DuckDuckGo automatically.

---

### 3. Apify Token (Optional - for Trending Agent)

**What it's for:** Scrapes Instagram and social media for paparazzi content analysis

**How to get it:**
1. Visit https://console.apify.com/
2. Sign up for a free account
3. Go to Settings → Integrations
4. Copy your API token

**Where to add it:**
```env
APIFY_TOKEN=YOUR_TOKEN_HERE
```

**Note:** Without this, the Trending Agent will skip Instagram scraping but still work with news sources.

---

### 4. Supabase Database (Optional - for persistence)

**What it's for:** Stores claims, evidence, and verification results

**How to get it:**
1. Visit https://supabase.com/
2. Create a new project (free tier available)
3. Go to Project Settings → API
4. Copy the URL and service_role key

**Where to add it:**
```env
SUPABASE_URL=https://your-project.supabase.co
SUPABASE_SERVICE_ROLE_KEY=YOUR_SERVICE_ROLE_KEY
```

**Note:** The system will work in demo mode without this, using cached data.

---

## Quick Setup Steps

1. **Copy the `.env` file template:**
   - Copy `.env.example` to `.env`
   - Open it in a text editor

2. **Add your API keys:**
   - Replace the placeholder values with your actual keys
   - Keep the format: `KEY_NAME=value` (no spaces around =)

3. **Restart the server:**
   ```bash
   # Stop the current server (Ctrl+C)
   # Then restart it
   uvicorn main:app --reload
   ```

4. **Verify setup:**
   - Check the startup logs
   - Warnings about missing keys should disappear
   - Run `python scripts/check_env.py` to confirm configuration

---

## Priority Levels

**🔴 Must Have:**
- `LLM_API_KEY` - Core AI functionality won't work without this (unless DEMO_MODE=true)

**🟡 Recommended:**
- `SUPABASE_URL` + `SUPABASE_SERVICE_ROLE_KEY` - For saving claims permanently

**🟢 Optional (Enhanced Features):**
- `TAVILY_API_KEY` - Web search for evidence gathering
- `APIFY_TOKEN` - Instagram scraping for Trending Agent
- `TWILIO_*` - WhatsApp/SMS alerts
- `ADMIN_API_KEY` - Optional now; will protect write/expensive endpoints in a future security-hardening step

---

## Troubleshooting

**Q: I added keys but still see warnings**
- Make sure there are no extra spaces in the `.env` file
- Ensure the file is named exactly `.env` (not `.env.txt`)
- Restart the server after making changes
- Run `python scripts/check_env.py` to diagnose

**Q: Can I test without any API keys?**
- Yes! Set `DEMO_MODE=true` and the system will work with labeled demo data
- You'll see warnings but core functionality remains

**Q: How do I hide my API keys from Git?**
- The `.env` file is already in `.gitignore`
- Never commit API keys to GitHub
- Share keys securely (password manager, environment variables in deployment)

---

## Cost Estimate

| Service | Free Tier | Cost After Free |
|---------|-----------|-----------------|
| Groq (LLM) | 14,400 req/day | Pay-as-you-go |
| Tavily Search | 1,000 req/month | Pay-as-you-go |
| Apify | 5 actors/month | ~$49/month |
| Supabase | 500MB storage | ~$25/month |

**For development/testing:** You can stay within free tiers!

---

## Support

If you run into issues:
1. Check the server logs for specific error messages
2. Verify your API keys are valid by testing them in the provider's dashboard
3. Ensure all services are active and not suspended
4. Run `python scripts/check_env.py --live` to test provider connectivity

**Note:** The system is designed to degrade gracefully - missing optional keys will reduce features but not break the app.
