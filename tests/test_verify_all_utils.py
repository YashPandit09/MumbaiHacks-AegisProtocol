"""Unit tests for verify_all.py utility functions.

Tests the inline event handler regex and other helpers used in Section 6.4.
"""

from __future__ import annotations

import re

import pytest

# The inline handler regex from verify_all.py Section 6.4
INLINE_HANDLER_RE = re.compile(r'\son[a-z]+=["\']')


def test_inline_handler_regex_matches_real_handlers():
    """Real inline event handlers must be matched."""
    samples = [
        '<button onclick="fillExample(\'foo\')">',
        '<div onsubmit="handleSubmit()">',
        '<a onmouseover="track(this)">',
        ' onclick="doSomething()"',
        ' onchange="updateValue()"',
    ]
    for sample in samples:
        assert INLINE_HANDLER_RE.search(sample), (
            f"Should match inline handler in: {sample!r}"
        )


def test_inline_handler_regex_rejects_false_positives():
    """Non-handler attributes containing 'on' must NOT be matched."""
    samples = [
        'content="text/html"',
        'data-onclick="foo"',
        'onclick',  # no = or quote
        'onclick=',  # no quote
        'title="click here"',
        'class="button"',
    ]
    for sample in samples:
        assert not INLINE_HANDLER_RE.search(sample), (
            f"Should NOT match false positive: {sample!r}"
        )


def test_inline_handler_rejects_content_attribute():
    """The `content=` attribute must not be matched as an inline handler."""
    assert not INLINE_HANDLER_RE.search('content="text/html"')
    assert not INLINE_HANDLER_RE.search('<meta content="width=device-width">')
