"""Tests for log redaction filter."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import logging
from unittest.mock import MagicMock

from backend.config import Settings
from backend.log_redaction import SecretRedactionFilter, _secret_values, install_redaction


def test_secret_values_excludes_placeholders():
    s = Settings(
        GEMINI_API_KEY="your-gemini-api-key-here-replace-me",
        ADMIN_API_KEY="real-admin-key-value",
    )
    vals = _secret_values(s)
    assert "real-admin-key-value" in vals
    assert "your-gemini-api-key-here-replace-me" not in vals


def test_redaction_filter_redacts_configured_secrets():
    s = Settings(
        GEMINI_API_KEY="sk-very-secret-gemini-key-12345",
    )
    filter = SecretRedactionFilter(settings=s)

    record = logging.LogRecord(
        name="test",
        level=logging.INFO,
        pathname="",
        lineno=0,
        msg="Using key sk-very-secret-gemini-key-12345 for request",
        args=None,
        exc_info=None,
    )
    filter.filter(record)
    assert "sk-very-secret-gemini-key-12345" not in record.getMessage()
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
        msg="Request to https://api.example.com/?api_key=sk-live-1234567890",
        args=None,
        exc_info=None,
    )
    filter.filter(record)
    assert "sk-live-1234567890" not in record.getMessage()
    assert "**REDACTED**" in record.getMessage()


def test_install_redaction_adds_filter():
    """install_redaction() should add the filter to root and uvicorn loggers."""
    # Just verify it doesn't crash
    install_redaction()
    root = logging.getLogger()
    assert any(isinstance(f, SecretRedactionFilter) for f in root.filters)
