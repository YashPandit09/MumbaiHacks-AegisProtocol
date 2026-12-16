"""Tests for config/SecretStr and placeholder detection."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from backend.config import Settings, _is_placeholder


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
        LLM_API_KEY="sk-real-llm-key-value-here",
    )
    assert s.has_llm is True


def test_effective_search_provider_tavily_with_key():
    """Tavily provider is used when key is configured."""
    s = Settings(
        SEARCH_PROVIDER="tavily",
        TAVILY_API_KEY="tvly-real-tavily-key-value",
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


def test_has_admin_key():
    s = Settings(ADMIN_API_KEY=None)
    assert s.has_admin_key is False

    s = Settings(ADMIN_API_KEY="your-admin-api-key-here-replace-me")
    assert s.has_admin_key is False

    s = Settings(ADMIN_API_KEY="real-admin-key-12345")
    assert s.has_admin_key is True


def test_has_tavily():
    s = Settings(TAVILY_API_KEY=None)
    assert s.has_tavily is False

    s = Settings(TAVILY_API_KEY="your-tavily-api-key-here-replace-me")
    assert s.has_tavily is False

    s = Settings(TAVILY_API_KEY="tvly-real-tavily-key-abcde")
    assert s.has_tavily is True


def test_safe_summary_no_secrets():
    """safe_summary() must never contain secret values."""
    s = Settings(
        LLM_API_KEY="sk-very-secret-llm-key-12345",
        ADMIN_API_KEY="sk-very-secret-admin-key-67890",
    )
    summary = s.safe_summary()
    summary_str = str(summary)
    assert "sk-very-secret" not in summary_str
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
            {"source_url": "https://a.example/1", "domain": "a.example", "title": "A", "summary": "S1", "stance": "supporting"},
            {"source_url": "https://b.example/2", "domain": "b.example", "title": "B", "summary": "S2", "stance": "refuting"},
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
