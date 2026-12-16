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
