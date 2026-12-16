"""Check environment configuration status.

Loads settings and prints a table: variable | status (set / missing / placeholder)
| note. Never prints secret values — shows only length and a masked prefix
(abc***).

Usage:
  python scripts/check_env.py              # static check only
  python scripts/check_env.py --live       # also make one cheap real call per
                                            # configured provider
"""

import argparse
import sys
import time
from pathlib import Path
from typing import Optional

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from backend.config import get_settings, _is_placeholder


def _masked(value: Optional[str]) -> str:
    """Return a masked representation: length + first-3-chars prefix."""
    if value is None:
        return "missing"
    raw = value.get_secret_value() if hasattr(value, "get_secret_value") else value
    if _is_placeholder(raw):
        return "placeholder"
    cleaned = raw.strip().strip('"').strip("'")
    if not cleaned:
        return "placeholder"
    prefix = cleaned[:3]
    return f"{len(cleaned)} chars ({prefix}***)"


def print_table(settings) -> int:
    """Print the configuration table. Returns count of missing required items."""
    rows = []

    # LLM (required unless DEMO_MODE)
    gemini_keys = settings.gemini_keys
    if gemini_keys:
        total = sum(len(k) for k in gemini_keys)
        rows.append(
            ("GEMINI_API_KEY / _1 / _2", "set", f"{len(gemini_keys)} key(s), {total} total chars", "LLM")
        )
    else:
        status = "missing" if not settings.DEMO_MODE else "missing (demo mode ok)"
        rows.append(("GEMINI_API_KEY / _1 / _2", status, "—", "LLM (required unless DEMO_MODE)"))

    # Admin key
    if settings.has_admin_key:
        rows.append(
            ("ADMIN_API_KEY", "set", _masked(settings.ADMIN_API_KEY), "App security")
        )
    else:
        status = "missing" if not settings.DEMO_MODE else "missing (demo mode ok)"
        rows.append(("ADMIN_API_KEY", status, "—", "App security (required unless DEMO_MODE)"))

    # Search / scraping (optional)
    if settings.has_apify:
        rows.append(
            ("APIFY_TOKEN", "set", _masked(settings.APIFY_TOKEN), "Instagram/Twitter scraping")
        )
    else:
        rows.append(("APIFY_TOKEN", "missing", "—", "Optional (Trending/Personal Watch degraded)"))

    # Supabase (left untouched — handled separately)
    if settings.has_supabase:
        rows.append(("SUPABASE_URL + KEY", "set", "present", "Database (separate step)"))
    else:
        rows.append(("SUPABASE_URL + KEY", "missing", "—", "Database (separate step)"))

    # Twilio (optional)
    twilio_ok = bool(
        settings.TWILIO_ACCOUNT_SID
        and settings.TWILIO_AUTH_TOKEN
        and settings.TWILIO_PHONE_NUMBER
    )
    if twilio_ok:
        rows.append(("TWILIO_*", "set", "present", "WhatsApp/SMS alerts"))
    else:
        rows.append(("TWILIO_*", "missing", "—", "Optional (alerts disabled)"))

    # App settings
    rows.append(("ALLOWED_ORIGINS", "set", settings.ALLOWED_ORIGINS, "CORS"))
    rows.append(("ENVIRONMENT", "set", settings.ENVIRONMENT, "App mode"))
    rows.append(("DEMO_MODE", "set", str(settings.DEMO_MODE), "Demo mode"))
    rows.append(("LOG_LEVEL", "set", settings.LOG_LEVEL, "Logging"))
    rows.append(("GEMINI_MODEL", "set", settings.GEMINI_MODEL, "LLM model"))

    # Print table
    widths = [max(len(r[0]) for r in rows), max(len(r[1]) for r in rows)]
    header = f"{'Variable':<{widths[0]}} | {'Status':<{widths[1]}} | Note"
    print("\nEnvironment Configuration")
    print("=" * len(header))
    print(header)
    print("-" * len(header))
    for var, status, detail, note in rows:
        print(f"{var:<{widths[0]}} | {status:<{widths[1]}} | {detail}  [{note}]")
    print()

    # Count required missing
    required_missing = 0
    for var, status, _, _ in rows:
        if status == "missing" and "demo mode ok" not in status:
            required_missing += 1

    return required_missing


def live_check(settings) -> list:
    """Perform one cheap real call per configured provider.

    Returns list of (provider, status, latency_ms, reason).
    """
    results = []

    # LLM: models.list via Google Generative AI
    if settings.has_gemini:
        try:
            import google.generativeai as genai

            api_key = settings.gemini_keys[0]
            genai.configure(api_key=api_key)
            model = genai.GenerativeModel(settings.GEMINI_MODEL)
            start = time.time()
            # models.list is lightweight; just list models
            models = list(genai.list_models())
            latency = int((time.time() - start) * 1000)
            results.append(("Gemini (models.list)", "OK", latency, f"{len(models)} models listed"))
        except Exception as e:
            latency = 0
            reason = str(e)[:80]
            if "401" in reason or "403" in reason:
                reason = "401/403 invalid key"
            elif "429" in reason:
                reason = "429 rate limited"
            elif "network" in reason.lower() or "connection" in reason.lower():
                reason = "network error"
            results.append(("Gemini (models.list)", "FAIL", latency, reason))
    else:
        results.append(("Gemini (models.list)", "SKIP", 0, "not configured"))

    # Tavily: tiny search (only if TVLY key present in env, not via settings)
    # (Tavily is not a settings field; check env directly)
    import os

    tvly_key = os.environ.get("TVLY_API_KEY", "")
    if tvly_key and not _is_placeholder(tvly_key):
        try:
            import requests

            start = time.time()
            r = requests.post(
                "https://api.tavily.com/search",
                json={"api_key": tvly_key, "query": "test", "max_results": 1},
                timeout=10,
            )
            latency = int((time.time() - start) * 1000)
            if r.status_code == 200:
                results.append(("Tavily (search)", "OK", latency, "search returned"))
            else:
                results.append(("Tavily (search)", "FAIL", latency, f"HTTP {r.status_code}"))
        except Exception as e:
            results.append(("Tavily (search)", "FAIL", 0, str(e)[:80]))
    else:
        results.append(("Tavily (search)", "SKIP", 0, "not configured"))

    # yfinance: quote for AAPL
    try:
        import yfinance as yf

        start = time.time()
        tk = yf.Ticker("AAPL")
        hist = tk.history(period="1d", interval="1d")
        latency = int((time.time() - start) * 1000)
        if not hist.empty:
            results.append(("yfinance (AAPL quote)", "OK", latency, "price data returned"))
        else:
            results.append(("yfinance (AAPL quote)", "FAIL", latency, "no price data"))
    except Exception as e:
        results.append(("yfinance (AAPL quote)", "FAIL", 0, str(e)[:80]))

    return results


def main() -> None:
    parser = argparse.ArgumentParser(description="Check environment configuration")
    parser.add_argument(
        "--live",
        action="store_true",
        help="Make one cheap real call per configured provider",
    )
    args = parser.parse_args()

    settings = get_settings()

    missing_required = print_table(settings)

    if args.live:
        print("Live Provider Checks")
        print("=" * 40)
        live_results = live_check(settings)
        for provider, status, latency, reason in live_results:
            lat_str = f"{latency}ms" if latency else "—"
            print(f"{provider:<28} | {status:<6} | {lat_str:<8} | {reason}")
        print()

        # Count live failures
        live_failures = sum(1 for _, status, _, _ in live_results if status == "FAIL")
        if live_failures:
            print(f"{live_failures} live check(s) failed.")
            sys.exit(1)

    if missing_required:
        print(f"{missing_required} required item(s) missing.")
        sys.exit(1)

    print("All required items present.")
    sys.exit(0)


if __name__ == "__main__":
    main()
