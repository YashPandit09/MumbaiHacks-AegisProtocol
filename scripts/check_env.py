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
    llm_raw = settings.LLM_API_KEY.get_secret_value() if settings.LLM_API_KEY else None
    if settings.has_llm:
        rows.append(
            (
                "LLM_API_KEY",
                "set",
                _masked(settings.LLM_API_KEY),
                f"LLM (base: {settings.LLM_BASE_URL})",
            )
        )
    elif llm_raw is not None:
        rows.append(
            (
                "LLM_API_KEY",
                "placeholder",
                "—",
                "LLM value is a template placeholder — treated as unconfigured",
            )
        )
    else:
        status = "missing" if not settings.DEMO_MODE else "missing (demo mode ok)"
        rows.append(("LLM_API_KEY", status, "—", "LLM (required unless DEMO_MODE)"))

    # LLM model & settings
    rows.append(("LLM_MODEL", "set", settings.LLM_MODEL, "LLM primary model"))
    rows.append(("LLM_FALLBACK_MODEL", "set", settings.LLM_FALLBACK_MODEL, "LLM fallback model"))
    rows.append(("LLM_JSON_MODE", "set", settings.LLM_JSON_MODE, "Structured output mode"))
    rows.append(("LLM_REASONING_EFFORT", "set", settings.LLM_REASONING_EFFORT, "Reasoning effort"))
    rows.append(
        ("LLM_TIMEOUT_SECONDS", "set", str(settings.LLM_TIMEOUT_SECONDS), "LLM request timeout")
    )
    rows.append(("LLM_MAX_RETRIES", "set", str(settings.LLM_MAX_RETRIES), "LLM max retries"))
    rows.append(("MAX_CLAIM_CHARS", "set", str(settings.MAX_CLAIM_CHARS), "Max claim length"))

    # Search provider
    rows.append(("SEARCH_PROVIDER", "set", settings.effective_search_provider, "Search provider"))
    rows.append(
        ("SEARCH_MAX_RESULTS", "set", str(settings.SEARCH_MAX_RESULTS), "Max search results")
    )

    # Tavily (optional)
    tavily_raw = settings.TAVILY_API_KEY.get_secret_value() if settings.TAVILY_API_KEY else None
    if settings.has_tavily:
        rows.append(
            ("TAVILY_API_KEY", "set", _masked(settings.TAVILY_API_KEY), "Tavily web search")
        )
    elif tavily_raw is not None:
        rows.append(
            (
                "TAVILY_API_KEY",
                "placeholder",
                "—",
                "Tavily value is a template placeholder — treated as unconfigured",
            )
        )
    else:
        rows.append(("TAVILY_API_KEY", "missing", "—", "Optional (falls back to DuckDuckGo)"))

    # Admin key (optional now)
    admin_raw = settings.ADMIN_API_KEY.get_secret_value() if settings.ADMIN_API_KEY else None
    if settings.has_admin_key:
        rows.append(
            ("ADMIN_API_KEY", "set", _masked(settings.ADMIN_API_KEY), "App security (future)")
        )
    elif admin_raw is not None:
        rows.append(
            (
                "ADMIN_API_KEY",
                "placeholder",
                "—",
                "Admin value is a template placeholder — treated as unconfigured",
            )
        )
    else:
        rows.append(("ADMIN_API_KEY", "missing", "—", "Optional now; required in production"))

    # Search / scraping (optional integrations)
    apify_raw = settings.APIFY_TOKEN.get_secret_value() if settings.APIFY_TOKEN else None
    if settings.has_apify:
        rows.append(
            ("APIFY_TOKEN", "set", _masked(settings.APIFY_TOKEN), "Instagram/Twitter scraping")
        )
    elif apify_raw is not None:
        rows.append(
            (
                "APIFY_TOKEN",
                "placeholder",
                "—",
                "APIFY value is a template placeholder — treated as unconfigured",
            )
        )
    else:
        rows.append(("APIFY_TOKEN", "missing", "—", "Optional (Trending/Personal Watch degraded)"))

    # Supabase
    if settings.has_supabase:
        rows.append(("SUPABASE_URL + KEY", "set", "present", "Database (separate step)"))
    elif settings.SUPABASE_URL or settings.SUPABASE_SERVICE_ROLE_KEY:
        rows.append(
            (
                "SUPABASE_URL + KEY",
                "placeholder",
                "—",
                "Supabase values are template placeholders — treated as unconfigured",
            )
        )
    else:
        rows.append(("SUPABASE_URL + KEY", "missing", "—", "Database (separate step)"))

    # Twilio (optional)
    twilio_values = {
        "TWILIO_ACCOUNT_SID": settings.TWILIO_ACCOUNT_SID,
        "TWILIO_AUTH_TOKEN": settings.TWILIO_AUTH_TOKEN,
        "TWILIO_PHONE_NUMBER": settings.TWILIO_PHONE_NUMBER,
    }
    twilio_any_set = any(v is not None for v in twilio_values.values())
    if settings.has_twilio:
        rows.append(("TWILIO_*", "set", "present", "WhatsApp/SMS alerts"))
    elif twilio_any_set:
        rows.append(
            (
                "TWILIO_*",
                "placeholder",
                "—",
                "Twilio values are template placeholders — treated as unconfigured",
            )
        )
    else:
        rows.append(("TWILIO_*", "missing", "—", "Optional (alerts disabled)"))

    # App settings
    rows.append(("ALLOWED_ORIGINS", "set", settings.ALLOWED_ORIGINS, "CORS"))
    rows.append(("ENVIRONMENT", "set", settings.ENVIRONMENT, "App mode"))
    rows.append(("DEMO_MODE", "set", str(settings.DEMO_MODE), "Demo mode"))
    rows.append(("LOG_LEVEL", "set", settings.LOG_LEVEL, "Logging"))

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

    # Count required missing (only LLM_API_KEY unless DEMO_MODE)
    required_missing = 0 if (settings.has_llm or settings.DEMO_MODE) else 1

    return required_missing


def live_check(settings) -> list:
    """Perform one cheap real call per configured provider via check_llm + yfinance.

    Returns list of (provider, status, latency_ms, reason).
    """
    import asyncio
    from scripts.check_llm import run_live_diagnostics

    results, _ = asyncio.run(run_live_diagnostics())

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
