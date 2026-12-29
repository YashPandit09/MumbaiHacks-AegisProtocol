"""Tests for config/SecretStr and placeholder detection."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from backend.config import Settings, _is_placeholder, get_settings

REPO_ROOT = Path(__file__).resolve().parent.parent


def test_is_placeholder():
    assert _is_placeholder(None) is True
    assert _is_placeholder("") is True
    assert _is_placeholder("   ") is True
    assert _is_placeholder("your-llm-api-key-here-replace-me") is True
    assert _is_placeholder("changeme") is True
    assert _is_placeholder("sk-") is True
    assert _is_placeholder("sk-actual-real-key-value-here") is False
    assert _is_placeholder("real-key-value") is False


def test_secret_str_placeholder_treated_as_missing():
    """Placeholder SecretStr values should be treated as not configured."""
    s = Settings(
        LLM_API_KEY="your-llm-api-key-here-replace-me",
    )
    assert s.has_llm is False


def test_secret_str_real_key_configured():
    """Real SecretStr values should be detected as configured."""
    s = Settings(
        LLM_API_KEY="sk-fake-llm-key-value-here",
    )
    assert s.has_llm is True


def test_effective_search_provider_tavily_with_key():
    """Tavily provider is used when key is configured."""
    s = Settings(
        SEARCH_PROVIDER="tavily",
        TAVILY_API_KEY="tvly-fake-tavily-key-value",
    )
    assert s.effective_search_provider == "tavily"


def test_effective_search_provider_tavily_falls_back_to_duckduckgo():
    """Tavily falls back to duckduckgo when no key is configured."""
    s = Settings(
        SEARCH_PROVIDER="tavily",
        TAVILY_API_KEY="your-tavily-api-key-here-replace-me",
    )
    assert s.effective_search_provider == "duckduckgo"


def test_effective_search_provider_duckduckgo():
    """DuckDuckGo provider is used as-is."""
    s = Settings(SEARCH_PROVIDER="duckduckgo")
    assert s.effective_search_provider == "duckduckgo"


def test_effective_search_provider_none():
    """None provider returns none."""
    s = Settings(SEARCH_PROVIDER="none")
    assert s.effective_search_provider == "none"


def test_has_supabase():
    s = Settings(SUPABASE_URL=None, SUPABASE_SERVICE_ROLE_KEY=None)
    assert s.has_supabase is False

    # Placeholder URL + placeholder key -> not configured
    s = Settings(
        SUPABASE_URL="https://your-project.supabase.co",
        SUPABASE_SERVICE_ROLE_KEY="your-supabase-service-role-key-here-replace-me",
    )
    assert s.has_supabase is False

    # Real URL + real key -> configured
    s = Settings(
        SUPABASE_URL="https://myproject.supabase.co",
        SUPABASE_SERVICE_ROLE_KEY="fake-test-supabase-service-role-key-abcdef123456",
    )
    assert s.has_supabase is True

    # Placeholder URL only -> not configured
    s = Settings(
        SUPABASE_URL="https://your-project.supabase.co",
        SUPABASE_SERVICE_ROLE_KEY="fake-test-supabase-service-role-key-abcdef123456",
    )
    assert s.has_supabase is False


def test_has_apify():
    s = Settings(APIFY_TOKEN=None)
    assert s.has_apify is False

    s = Settings(APIFY_TOKEN="apify_api_your-token-here-replace-me")
    assert s.has_apify is False

    s = Settings(APIFY_TOKEN="apify_api_fake-test-token-value-abcdef123456")
    assert s.has_apify is True


def test_has_twilio():
    s = Settings(
        TWILIO_ACCOUNT_SID=None,
        TWILIO_AUTH_TOKEN=None,
        TWILIO_PHONE_NUMBER=None,
    )
    assert s.has_twilio is False

    # All placeholders -> not configured
    s = Settings(
        TWILIO_ACCOUNT_SID="your-twilio-account-sid-here-replace-me",
        TWILIO_AUTH_TOKEN="your-twilio-auth-token-here-replace-me",
        TWILIO_PHONE_NUMBER="+15551234567",
    )
    assert s.has_twilio is False

    # All real -> configured
    s = Settings(
        TWILIO_ACCOUNT_SID="ACfake-test-twilio-account-sid-12345",
        TWILIO_AUTH_TOKEN="fake-test-twilio-auth-token-value-67890",
        TWILIO_PHONE_NUMBER="+14155551234",
    )
    assert s.has_twilio is True


def test_placeholder_patterns():
    """_is_placeholder must catch all placeholder marker patterns."""
    assert _is_placeholder("https://your-project.supabase.co") is True
    assert _is_placeholder("your-supabase-service-role-key-here-replace-me") is True
    assert _is_placeholder("your-twilio-account-sid-here-replace-me") is True
    assert _is_placeholder("apify_api_your-token-here-replace-me") is True
    assert _is_placeholder("xxx") is True
    assert _is_placeholder("https://example.com/placeholder") is True
    assert _is_placeholder("changeme") is True
    assert _is_placeholder("your-llm-key") is True

    assert _is_placeholder("sk-fake-llm-key-12345678") is False
    assert _is_placeholder("tvly-fake-tavily-key-abcdef") is False
    assert _is_placeholder("https://myproject.supabase.co") is False
    assert _is_placeholder("+14155551234") is False


def test_safe_summary_no_secrets():
    """safe_summary() must never contain secret values."""
    s = Settings(
        LLM_API_KEY="sk-fake-test-llm-key-12345",
        ADMIN_API_KEY="sk-fake-test-admin-key-67890",
    )
    summary = s.safe_summary()
    summary_str = str(summary)
    assert "sk-fake-test" not in summary_str
    assert "12345" not in summary_str
    assert "67890" not in summary_str
    assert summary["llm"] == "configured"
    assert summary["admin_api_key"] == "configured"


def test_search_provider_tavily_fallback_to_duckduckgo(caplog, monkeypatch):
    """When SEARCH_PROVIDER=tavily without a key, fall back to duckduckgo and warn once."""
    from backend.services import search_client as search_mod

    fake_settings = Settings(_env_file=None, SEARCH_PROVIDER="tavily", TAVILY_API_KEY=None)
    monkeypatch.setattr(search_mod, "get_settings", lambda: fake_settings)
    monkeypatch.setattr(search_mod, "_tavily_fallback_warned", False)

    with caplog.at_level("WARNING"):
        p1 = search_mod.get_search_provider()
        p2 = search_mod.get_search_provider()

    assert p1.name == "duckduckgo"
    assert p2.name == "duckduckgo"
    assert fake_settings.effective_search_provider == "duckduckgo"
    warnings = [r for r in caplog.records if "Falling back to DuckDuckGo" in r.getMessage()]
    assert len(warnings) == 1


def test_insert_evidence_bulk_and_search_provider_memory():
    """insert_evidence_bulk stores all rows and update_claim_final_result records search_provider."""
    from backend.db import database as db

    claim = db.insert_claim(
        claim_hash="test-hash-bulk-1",
        claim_text="Test claim for bulk evidence",
        normalized_text="test claim for bulk evidence",
    )
    cid = claim["id"]
    rows = db.insert_evidence_bulk(
        cid,
        [
            {
                "source_url": "https://a.example/1",
                "domain": "a.example",
                "title": "A",
                "summary": "S1",
                "stance": "supporting",
            },
            {
                "source_url": "https://b.example/2",
                "domain": "b.example",
                "title": "B",
                "summary": "S2",
                "stance": "refuting",
            },
            {"source_url": None, "summary": "S3", "stance": "neutral"},
        ],
    )
    assert len(rows) == 3
    assert len(db.get_evidence_by_claim_id(cid)) == 3

    updated = db.update_claim_final_result(
        claim_id=cid,
        verdict="Unverified",
        confidence=0.5,
        severity="Low",
        reasoning="Test",
        search_provider="duckduckgo",
    )
    assert updated["search_provider"] == "duckduckgo"


def test_placeholder_supabase_uses_in_memory_path(monkeypatch):
    """With placeholder Supabase values, no network call is attempted and claims use in-memory store."""
    import backend.db.database as db

    # Force fresh settings with placeholder Supabase values
    from backend.config import Settings

    db.get_supabase_client.cache_clear()
    get_settings.cache_clear()

    s = Settings(
        _env_file=None,
        SUPABASE_URL="https://your-project.supabase.co",
        SUPABASE_SERVICE_ROLE_KEY="your-supabase-service-role-key-here-replace-me",
    )
    assert s.has_supabase is False

    # Monkeypatch get_settings to return our placeholder settings
    monkeypatch.setattr(db, "get_settings", lambda: s)
    db.get_supabase_client.cache_clear()

    client = db.get_supabase_client()
    assert client is None, "Supabase client must be None for placeholder credentials"

    # Insert and retrieve via in-memory path
    claim = db.insert_claim(
        claim_hash="test-hash-supabase-1",
        claim_text="Test claim placeholder supabase",
        normalized_text="test claim placeholder supabase",
    )
    assert claim["status"] == "pending"
    assert claim["id"] is not None

    fetched = db.get_claim_by_hash("test-hash-supabase-1")
    assert fetched is not None
    assert fetched["claim_text"] == "Test claim placeholder supabase"

    # Evidence bulk insert via in-memory path
    rows = db.insert_evidence_bulk(
        claim["id"],
        [
            {
                "source_url": "https://a.example/1",
                "domain": "a.example",
                "title": "A",
                "summary": "S1",
                "stance": "supporting",
            },
        ],
    )
    assert len(rows) == 1
    assert len(db.get_evidence_by_claim_id(claim["id"])) == 1

    # Cleanup caches
    db.get_supabase_client.cache_clear()
    get_settings.cache_clear()


def test_new_llm_and_search_defaults_and_fallback_warning(caplog):
    """Verify PART 3/B2 defaults and warning when LLM_FALLBACK_MODEL == LLM_MODEL."""
    defaults = Settings(_env_file=None)
    assert defaults.LLM_BASE_URL == "https://api.groq.com/openai/v1"
    assert defaults.LLM_MODEL == "openai/gpt-oss-120b"
    assert defaults.LLM_FALLBACK_MODEL == "openai/gpt-oss-20b"
    assert defaults.LLM_JSON_MODE == "json_schema"
    assert defaults.LLM_REASONING_EFFORT == "low"
    assert defaults.LLM_TIMEOUT_SECONDS == 30.0
    assert defaults.LLM_MAX_RETRIES == 2
    assert defaults.MAX_CLAIM_CHARS == 2000
    assert defaults.SEARCH_PROVIDER == "tavily"
    assert defaults.SEARCH_MAX_RESULTS == 5

    with caplog.at_level("WARNING"):
        Settings(
            _env_file=None,
            LLM_MODEL="openai/gpt-oss-120b",
            LLM_FALLBACK_MODEL="openai/gpt-oss-120b",
        )
    assert any("equals LLM_MODEL" in r.getMessage() for r in caplog.records)


def test_env_example_fields_match_settings():
    """0D.6: Every field defined in .env.example must have a corresponding field in Settings."""
    env_example_path = REPO_ROOT / ".env.example"
    assert env_example_path.exists(), ".env.example must exist"

    # Parse .env.example: lines that are KEY=value pairs (not comments or blanks)
    defined_keys = set()
    for line in env_example_path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        if "=" in line:
            key = line.split("=", 1)[0].strip()
            defined_keys.add(key)

    settings_fields = set(Settings.model_fields.keys())

    missing = defined_keys - settings_fields
    assert not missing, f".env.example defines fields not present in Settings: {sorted(missing)}"


# ---------------------------------------------------------------------------
# H3: Secret scan canary tests
# ---------------------------------------------------------------------------


def test_h3_empty_short_secret_values_never_match():
    """H3(1): Empty or short secret values (< 12 chars) never trigger a leak."""
    from scripts.verify_all import scan_logs_for_secrets
    import logging

    # Build a minimal settings-like object with only short/empty secrets
    class _FakeSettings:
        TWILIO_AUTH_TOKEN = None
        TWILIO_ACCOUNT_SID = ""
        SHORT_KEY = "sk-"

    settings = _FakeSettings()
    records = [
        logging.LogRecord(
            name="test.logger",
            level=logging.WARNING,
            pathname="",
            lineno=0,
            msg="LLM rate limited (model=openai/gpt-oss-120b, attempt=1/3); sleeping 1.00s",
            args=None,
            exc_info=None,
        ),
    ]
    leaks = scan_logs_for_secrets(records, settings)
    assert leaks == [], f"Expected no leaks for short/empty secrets, got: {leaks}"


def test_h3_canary_in_log_record_produces_fail(caplog):
    """H3(2): An injected real-looking canary in a log record produces FAIL."""
    from scripts.verify_all import scan_logs_for_secrets
    import logging

    class _FakeSettings:
        LLM_API_KEY = None

    # Set a real-looking secret value (>= 12 chars, not placeholder)
    settings = _FakeSettings()
    from pydantic import SecretStr

    settings.LLM_API_KEY = SecretStr("gsk_longexamplesecretvalue12345")

    records = [
        logging.LogRecord(
            name="backend.llm_client",
            level=logging.WARNING,
            pathname="",
            lineno=0,
            msg=f"Using key {settings.LLM_API_KEY.get_secret_value()} for request",
            args=None,
            exc_info=None,
        ),
    ]
    leaks = scan_logs_for_secrets(records, settings)
    assert len(leaks) > 0, f"Expected leak for canary secret, got: {leaks}"
    # Report setting name and logger name, never the value
    assert "LLM_API_KEY" in leaks[0]
    assert "backend.llm_client" in leaks[0]
    assert "gsk_longexamplesecretvalue12345" not in leaks[0]


def test_h3_canary_in_stdout_produces_fail():
    """H3(2): Canary in stdout buffer produces FAIL via scan_text_for_secrets."""
    from scripts.verify_all import scan_text_for_secrets
    from pydantic import SecretStr

    class _FakeSettings:
        LLM_API_KEY = SecretStr("gsk_stdoutcanarytest12345")

    settings = _FakeSettings()
    leaks = scan_text_for_secrets(
        f"stdout output with {settings.LLM_API_KEY.get_secret_value()}",
        settings,
        source="stdout",
    )
    assert len(leaks) == 1
    assert "stdout" in leaks[0]
    assert "LLM_API_KEY" in leaks[0]
    assert "gsk_stdoutcanarytest12345" not in leaks[0]


def test_h3_canary_in_stderr_produces_fail():
    """H3(2): Canary in stderr buffer produces FAIL via scan_text_for_secrets."""
    from scripts.verify_all import scan_text_for_secrets
    from pydantic import SecretStr

    class _FakeSettings:
        ADMIN_API_KEY = SecretStr("gsk_stderrcanarytest12345")

    settings = _FakeSettings()
    leaks = scan_text_for_secrets(
        f"stderr error with {settings.ADMIN_API_KEY.get_secret_value()}",
        settings,
        source="stderr",
    )
    assert len(leaks) == 1
    assert "stderr" in leaks[0]
    assert "ADMIN_API_KEY" in leaks[0]
    assert "gsk_stderrcanarytest12345" not in leaks[0]


def test_h3_plain_str_sensitive_settings_are_scanned():
    """H3: Plain-str sensitive settings (Supabase/Twilio) are scanned without exposing values."""
    import logging
    from scripts.verify_all import scan_logs_for_secrets

    class _FakeSettings:
        SUPABASE_SERVICE_ROLE_KEY = "sb_secret_canary_value_12345"
        TWILIO_AUTH_TOKEN = "twilio_secret_canary_12345"
        TWILIO_ACCOUNT_SID = "AC_canary_sid_value_12345"

    settings = _FakeSettings()
    records = [
        logging.LogRecord(
            "db", logging.ERROR, "", 0, f"leak {settings.SUPABASE_SERVICE_ROLE_KEY}", None, None
        ),
        logging.LogRecord(
            "notify", logging.ERROR, "", 0, f"leak {settings.TWILIO_AUTH_TOKEN}", None, None
        ),
        logging.LogRecord(
            "notify", logging.ERROR, "", 0, f"leak {settings.TWILIO_ACCOUNT_SID}", None, None
        ),
    ]
    leaks = scan_logs_for_secrets(records, settings)
    assert len(leaks) == 3
    joined = "\n".join(leaks)
    for name in ("SUPABASE_SERVICE_ROLE_KEY", "TWILIO_AUTH_TOKEN", "TWILIO_ACCOUNT_SID"):
        assert name in joined
    for val in (
        settings.SUPABASE_SERVICE_ROLE_KEY,
        settings.TWILIO_AUTH_TOKEN,
        settings.TWILIO_ACCOUNT_SID,
    ):
        assert val not in joined


def test_verify_all_host_matches_domain_strict():
    """Host matching must reject suffix spoofing like evilreuters.com."""
    from scripts.verify_all import _host_matches_domain

    assert _host_matches_domain("https://reuters.com/article", "reuters.com") is True
    assert _host_matches_domain("https://www.reuters.com/article", "reuters.com") is True
    assert _host_matches_domain("https://evilreuters.com/article", "reuters.com") is False


def test_h3_429_warning_produces_pass():
    """H3(3): The 429 warning message (no secret) produces PASS."""
    from scripts.verify_all import scan_logs_for_secrets
    import logging

    class _FakeSettings:
        LLM_API_KEY = None

    settings = _FakeSettings()
    from pydantic import SecretStr

    settings.LLM_API_KEY = SecretStr("gsk_realkey1234567890")

    records = [
        logging.LogRecord(
            name="backend.llm_client",
            level=logging.WARNING,
            pathname="",
            lineno=0,
            msg="LLM rate limited (model=openai/gpt-oss-120b, attempt=1/3); sleeping 1.00s",
            args=None,
            exc_info=None,
        ),
    ]
    leaks = scan_logs_for_secrets(records, settings)
    assert leaks == [], f"Expected no leaks for 429 warning (no secret), got: {leaks}"


# ---------------------------------------------------------------------------
# H3: LLM metrics tests
# ---------------------------------------------------------------------------


def test_h3_llm_metrics_reset_and_snapshot():
    """H3: LLMMetrics reset and snapshot work correctly."""
    from backend.services.llm_client import (
        get_llm_metrics,
        reset_llm_state,
        record_llm_call,
        record_llm_429,
        record_llm_fallback,
        record_llm_downgrade,
        record_llm_cache_hit,
    )

    m = get_llm_metrics()
    m.reset()
    snap = m.snapshot()
    assert snap == {
        "calls": 0,
        "tokens": 0,
        "rate_limited_count": 0,
        "fallback_count": 0,
        "schema_downgrade_count": 0,
        "cache_hits": 0,
        "estimated_prompt_tokens": 0,
        "estimated_completion_tokens": 0,
        "actual_prompt_tokens": 0,
        "actual_completion_tokens": 0,
    }

    record_llm_call(100)
    record_llm_call(200)
    record_llm_429()
    record_llm_fallback()
    record_llm_downgrade()
    record_llm_cache_hit()

    snap = m.snapshot()
    assert snap["calls"] == 2
    assert snap["tokens"] == 300
    assert snap["rate_limited_count"] == 1
    assert snap["fallback_count"] == 1
    assert snap["schema_downgrade_count"] == 1
    assert snap["cache_hits"] == 1

    # Reset clears all
    reset_llm_state()
    snap = m.snapshot()
    assert snap == {
        "calls": 0,
        "tokens": 0,
        "rate_limited_count": 0,
        "fallback_count": 0,
        "schema_downgrade_count": 0,
        "cache_hits": 0,
        "estimated_prompt_tokens": 0,
        "estimated_completion_tokens": 0,
        "actual_prompt_tokens": 0,
        "actual_completion_tokens": 0,
    }
