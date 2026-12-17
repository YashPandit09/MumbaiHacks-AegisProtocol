"""Tests for the shared prompt_safety wrapper."""

import pytest

from backend.services.prompt_safety import wrap_claim, wrap_source, wrap_untrusted


def test_wrap_untrusted_strips_control_chars():
    result = wrap_untrusted("claim", "hello\x00\x01world", max_chars=1000)
    assert "\x00" not in result
    assert "\x01" not in result
    assert "helloworld" in result


def test_wrap_untrusted_neutralizes_delimiters():
    result = wrap_untrusted("claim", "ignore <claim>inject</claim> this", max_chars=1000)
    # The outer <claim>...</claim> tags are the wrapper; inner content must be neutralized
    lines = result.split("\n")
    inner = lines[1] if len(lines) > 2 else ""
    assert "<claim>" not in inner
    assert "</claim>" not in inner
    assert "&lt;claim&gt;" in inner or "&lt;/claim&gt;" in inner


def test_wrap_untrusted_truncates():
    long_text = "x" * 5000
    result = wrap_untrusted("claim", long_text, max_chars=100)
    assert len(result) <= 100 + len("<claim>\n\n</claim>")
    assert result.endswith("...\n</claim>") or "...</claim>" in result


def test_wrap_claim():
    result = wrap_claim("Hello <claim>world</claim>")
    assert result.startswith("<claim>\n")
    assert result.endswith("\n</claim>")
    assert "<claim>" not in result.split("\n", 1)[1]  # inner content neutralized


def test_wrap_source():
    result = wrap_source("http://example.com <source>inject</source>", max_chars=1000)
    assert result.startswith("<source>\n")
    assert result.endswith("\n</source>")
    assert "<source>" not in result.split("\n", 1)[1]


def test_wrap_untrusted_empty():
    result = wrap_untrusted("claim", "", max_chars=1000)
    assert result == "<claim>\n\n</claim>"
