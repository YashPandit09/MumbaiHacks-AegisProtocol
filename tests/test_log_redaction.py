"""Tests for log redaction filter."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import logging

from backend.config import Settings
from backend.log_redaction import SecretRedactionFilter, _secret_values, install_redaction


def test_secret_values_excludes_placeholders():
    s = Settings(
        LLM_API_KEY="your-llm-api-key-here-replace-me",
        ADMIN_API_KEY="fake-test-admin-key-value",
    )
    vals = _secret_values(s)
    assert "fake-test-admin-key-value" in vals
    assert "your-llm-api-key-here-replace-me" not in vals


def test_redaction_filter_redacts_configured_secrets():
    s = Settings(
        LLM_API_KEY="sk-fake-test-llm-key-12345",
    )
    filter = SecretRedactionFilter(settings=s)

    record = logging.LogRecord(
        name="test",
        level=logging.INFO,
        pathname="",
        lineno=0,
        msg="Using key sk-fake-test-llm-key-12345 for request",
        args=None,
        exc_info=None,
    )
    filter.filter(record)
    assert "sk-fake-test-llm-key-12345" not in record.getMessage()
    assert "**REDACTED**" in record.getMessage()


def test_redaction_filter_redacts_groq_key():
    """Groq keys (gsk_...) should be redacted by pattern."""
    filter = SecretRedactionFilter()

    record = logging.LogRecord(
        name="test",
        level=logging.INFO,
        pathname="",
        lineno=0,
        msg="Calling Groq with key gsk_TEST1234567890abcdef1234567890abcdef1234",
        args=None,
        exc_info=None,
    )
    filter.filter(record)
    assert "gsk_TEST1234567890abcdef1234567890abcdef1234" not in record.getMessage()
    assert "**REDACTED**" in record.getMessage()


def test_redaction_filter_redacts_tavily_key():
    """Tavily keys (tvly-...) should be redacted by pattern."""
    filter = SecretRedactionFilter()

    record = logging.LogRecord(
        name="test",
        level=logging.INFO,
        pathname="",
        lineno=0,
        msg="Calling Tavily with key tvly-TESTabcdef1234567890abcdef12",
        args=None,
        exc_info=None,
    )
    filter.filter(record)
    assert "tvly-TESTabcdef1234567890abcdef12" not in record.getMessage()
    assert "**REDACTED**" in record.getMessage()


def test_redaction_filter_redacts_bearer_token():
    filter = SecretRedactionFilter()

    record = logging.LogRecord(
        name="test",
        level=logging.INFO,
        pathname="",
        lineno=0,
        msg="Authorization: Bearer eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.xxx.yyy",
        args=None,
        exc_info=None,
    )
    filter.filter(record)
    assert "eyJ" not in record.getMessage()
    assert "**REDACTED**" in record.getMessage()


def test_redaction_filter_redacts_api_key_query_param():
    filter = SecretRedactionFilter()

    record = logging.LogRecord(
        name="test",
        level=logging.INFO,
        pathname="",
        lineno=0,
        msg="Request to https://api.example.com/?api_key=sk-fake-test-1234567890",
        args=None,
        exc_info=None,
    )
    filter.filter(record)
    assert "sk-fake-test-1234567890" not in record.getMessage()
    assert "**REDACTED**" in record.getMessage()


def test_install_redaction_adds_filter():
    """install_redaction() should add the filter to root and uvicorn loggers."""
    # Just verify it doesn't crash
    install_redaction()
    root = logging.getLogger()
    assert any(isinstance(f, SecretRedactionFilter) for f in root.filters)


def test_parameterized_log_record_redacted_without_typeerror():
    """LogRecords with %-formatting args (like httpx) must not raise TypeError."""
    s = Settings(LLM_API_KEY="gsk_FAKE1234567890abcdef1234567890")
    filt = SecretRedactionFilter(settings=s)

    record = logging.LogRecord(
        name="httpx",
        level=logging.INFO,
        pathname="",
        lineno=0,
        msg='HTTP Request: %s %s "%s %d %s"',
        args=(
            "GET",
            "https://example.com/?key=gsk_FAKE1234567890abcdef1234567890",
            "HTTP/1.1",
            200,
            "OK",
        ),
        exc_info=None,
    )
    assert filt.filter(record) is True
    formatted = record.getMessage()
    assert "gsk_FAKE1234567890abcdef1234567890" not in formatted
    assert "**REDACTED**" in formatted
