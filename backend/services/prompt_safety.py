"""Shared prompt-safety helpers for all LLM prompts.

Provides a single `wrap_untrusted()` function that every LLM prompt builder
must use when embedding untrusted data into a prompt. This prevents
prompt-injection via delimiter tags (<claim>, <source>, etc.) and control
characters.

Untrusted input registry (each must be wrapped via wrap_untrusted() or
sanitize_untrusted_text() before interpolation into an LLM prompt):

| Input           | Wrapper / Sanitizer     | Tag / Use                                      |
|-----------------|-------------------------|------------------------------------------------|
| claim text      | wrap_claim() / wrap_untrusted("claim", ...) | <claim>...</claim> in judge/query/explain prompts |
| source title    | sanitize_untrusted_text()      | title: ... inside <source id="N"> block         |
| source url      | sanitize_untrusted_text()      | url: ... inside <source id="N"> block           |
| source domain   | sanitize_untrusted_text()      | domain: ... inside <source id="N"> block        |
| source snippet  | sanitize_untrusted_text()      | snippet: ... inside <source id="N"> block       |
| **sources**     | sanitize_untrusted_text() (each field) | <source id="N">...</source> blocks in judge prompt |
| model output    | (validated via Pydantic schema) | Never interpolated raw into a prompt            |

All untrusted inputs must be wrapped via `wrap_untrusted()` or
`sanitize_untrusted_text()` before being interpolated into an LLM prompt.
"""

from __future__ import annotations

import re

_CONTROL_CHARS_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_DELIMITER_TAG_RE = re.compile(r"<(/?\s*\w+[^>]*)>", re.IGNORECASE)
_PARTIAL_DELIMITER_RE = re.compile(r"<(/?\s*\w+\b)", re.IGNORECASE)


def _strip_control_chars(text: str) -> str:
    """Remove control characters that could be used to hide delimiter tags."""
    return _CONTROL_CHARS_RE.sub("", text)


def _neutralize_delimiters(text: str) -> str:
    """Neutralize delimiter tags that could be used for prompt injection.

    Replaces <claim>, </claim>, <source>, </source> and partial forms with
    harmless bracket-text so they cannot be interpreted as structural tags
    by the LLM.
    """
    text = _DELIMITER_TAG_RE.sub(
        lambda m: m.group(0).replace("<", "&lt;").replace(">", "&gt;"), text
    )
    text = _PARTIAL_DELIMITER_RE.sub(
        lambda m: m.group(0).replace("<", "&lt;"), text
    )
    return text


def wrap_untrusted(tag: str, text: str, max_chars: int = 2000) -> str:
    """Wrap untrusted text for safe inclusion in an LLM prompt.

    Args:
        tag: The XML-style tag name (e.g. "claim", "source").
        text: The untrusted text to wrap.
        max_chars: Maximum characters to keep (truncates with ellipsis).

    Returns:
        A safely wrapped string like:
          <claim>
            sanitized text here
          </claim>
    """
    cleaned = _strip_control_chars(str(text or ""))
    cleaned = _neutralize_delimiters(cleaned)
    if len(cleaned) > max_chars:
        cleaned = cleaned[: max_chars - 3].rstrip() + "..."
    return f"<{tag}>\n{cleaned}\n</{tag}>"


def wrap_claim(claim_text: str, max_chars: int = 2000) -> str:
    """Wrap untrusted claim text for safe inclusion in an LLM prompt."""
    return wrap_untrusted("claim", claim_text, max_chars)


def wrap_source(source_text: str, max_chars: int = 1500) -> str:
    """Wrap untrusted source text for safe inclusion in an LLM prompt."""
    return wrap_untrusted("source", source_text, max_chars)


def sanitize_untrusted_text(text: str, max_chars: int | None = None) -> str:
    """Strip control chars, neutralize <source>/<claim> delimiters, truncate.

    Unlike wrap_untrusted, this does NOT add wrapper tags — it only cleans
    the text content. Use this for fields inside an already-wrapped block.
    """
    cleaned = _strip_control_chars(str(text or ""))
    cleaned = _neutralize_delimiters(cleaned)
    if max_chars is not None and len(cleaned) > max_chars:
        cleaned = cleaned[: max_chars - 3].rstrip() + "..."
    return cleaned
