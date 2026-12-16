"""Tests for config/SecretStr and placeholder detection."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from backend.config import Settings, _is_placeholder


def test_is_placeholder():
    assert _is_placeholder(None) is True
    assert _is_placeholder("") is True
    assert _is_placeholder("   ") is True
    assert _is_placeholder("your-gemini-api-key-here-replace-me") is True
    assert _is_placeholder("changeme") is True
    assert _is_placeholder("sk-") is True
    assert _is_placeholder("sk-actual-real-key-value-here") is False
    assert _is_placeholder("real-key-value") is False


def test_secret_str_placeholder_treated_as_missing():
    """Placeholder SecretStr values should be treated as not configured."""
    s = Settings(
        GEMINI_API_KEY="your-gemini-api-key-here-replace-me",
        GEMINI_API_KEY_1=None,
        GEMINI_API_KEY_2=None,
    )
    assert s.has_gemini is False
    assert len(s.gemini_keys) == 0


def test_secret_str_real_key_configured():
    """Real SecretStr values should be detected as configured."""
    s = Settings(
        GEMINI_API_KEY="sk-real-gemini-key-value-here",
        GEMINI_API_KEY_1=None,
        GEMINI_API_KEY_2=None,
    )
    assert s.has_gemini is True
    assert len(s.gemini_keys) == 1


def test_gemini_key_priority_order():
    """Priority: GEMINI_API_KEY_2 -> GEMINI_API_KEY_1 -> GEMINI_API_KEY."""
    s = Settings(
        GEMINI_API_KEY="key-primary",
        GEMINI_API_KEY_1="key-fallback-1",
        GEMINI_API_KEY_2="key-fallback-2",
    )
    keys = s.gemini_keys
    assert keys == ["key-fallback-2", "key-fallback-1", "key-primary"]


def test_gemini_key_dedup():
    """Duplicate keys should be deduplicated."""
    s = Settings(
        GEMINI_API_KEY="same-key",
        GEMINI_API_KEY_1="same-key",
        GEMINI_API_KEY_2="different-key",
    )
    keys = s.gemini_keys
    assert keys == ["different-key", "same-key"]


def test_has_admin_key():
    s = Settings(ADMIN_API_KEY=None)
    assert s.has_admin_key is False

    s = Settings(ADMIN_API_KEY="your-admin-api-key-here-replace-me")
    assert s.has_admin_key is False

    s = Settings(ADMIN_API_KEY="real-admin-key-12345")
    assert s.has_admin_key is True


def test_has_apify():
    s = Settings(APIFY_TOKEN=None)
    assert s.has_apify is False

    s = Settings(APIFY_TOKEN="your-apify-token-here-replace-me")
    assert s.has_apify is False

    s = Settings(APIFY_TOKEN="real-apify-token-abcde")
    assert s.has_apify is True


def test_safe_summary_no_secrets():
    """safe_summary() must never contain secret values."""
    s = Settings(
        GEMINI_API_KEY="sk-very-secret-gemini-key-12345",
        ADMIN_API_KEY="sk-very-secret-admin-key-67890",
    )
    summary = s.safe_summary()
    summary_str = str(summary)
    assert "sk-very-secret" not in summary_str
    assert "12345" not in summary_str
    assert "67890" not in summary_str
    assert summary["gemini"] == "configured"
    assert summary["admin_api_key"] == "configured"
