"""Log redaction filter that scrubs secret values from all log output.

Applied to ALL handlers (including uvicorn's) at startup. Redacts:
- Configured secret values (LLM keys, Tavily key, admin key, etc.)
- Common secret patterns: gsk_..., tvly-..., JWTs starting eyJ, Bearer tokens
- API key query parameters (api_key=, apikey=, key=)
"""

import logging
import re

from backend.config import _is_placeholder, get_settings


def truncate_for_log(value: object, limit: int = 20) -> str:
    """Truncate untrusted user input for logs, appending original length when truncated."""
    text = "" if value is None else str(value)
    if len(text) <= limit:
        return text
    return f"{text[:limit]}... (len={len(text)})"


def _secret_values(settings) -> list:
    """Collect all configured secret values that should be redacted."""
    values = []
    for field in (
        settings.LLM_API_KEY,
        settings.TAVILY_API_KEY,
        settings.ADMIN_API_KEY,
        settings.APIFY_TOKEN,
    ):
        if field is None:
            continue
        raw = field.get_secret_value()
        if _is_placeholder(raw) or not raw.strip():
            continue
        values.append(raw.strip().strip('"').strip("'"))
    # Deduplicate, longest first so longer matches win
    return sorted(set(values), key=len, reverse=True)


# Patterns for common secret formats
_SECRET_PATTERNS = [
    # gsk_... (Groq), tvly-... (Tavily), etc.
    (re.compile(r"\b(gsk_[A-Za-z0-9_-]{20,})"), "gsk_**REDACTED**"),
    (re.compile(r"\b(tvly-[A-Za-z0-9_-]{20,})"), "tvly_**REDACTED**"),
    # JWT access tokens: eyJ...
    (re.compile(r"\b(eyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+)"), "eyJ**REDACTED**"),
    # Bearer tokens in Authorization headers
    (re.compile(r"(?i)\b(Authorization:\s*Bearer\s+)[A-Za-z0-9._-]+"), r"\1**REDACTED**"),
    # api_key= / apikey= / key= query parameters
    (re.compile(r"(?i)([?&](api_key|apikey|key)=)[A-Za-z0-9._-]+"), r"\1**REDACTED**"),
    # x-api-key headers
    (re.compile(r"(?i)(x-api-key:\s*)[A-Za-z0-9._-]+"), r"\1**REDACTED**"),
]


class SecretRedactionFilter(logging.Filter):
    """Logging filter that redacts secrets from log records."""

    def __init__(self, settings=None):
        super().__init__()
        self._settings = settings or get_settings()
        self._secret_values = _secret_values(self._settings)

    def filter(self, record: logging.LogRecord) -> bool:
        # Redact configured secret values
        msg = record.getMessage()
        for val in self._secret_values:
            if val and len(val) >= 4:
                msg = msg.replace(val, "**REDACTED**")
                # Also redact masked prefix (first 4 chars)
                masked = val[:4] + "**REDACTED**"
                msg = msg.replace(masked, "**REDACTED**")

        # Redact common secret patterns
        for pattern, replacement in _SECRET_PATTERNS:
            msg = pattern.sub(replacement, msg)

        record.msg = msg
        record.args = ()
        return True


def install_redaction(settings=None) -> None:
    """Install the redaction filter on the root logger and all existing handlers."""
    redactor = SecretRedactionFilter(settings)

    # Root logger
    root = logging.getLogger()
    root.addFilter(redactor)

    # All existing handlers
    for handler in root.handlers:
        handler.addFilter(redactor)

    # Uvicorn loggers
    for name in ("uvicorn", "uvicorn.access", "uvicorn.error", "fastapi"):
        lg = logging.getLogger(name)
        lg.addFilter(redactor)
        for handler in lg.handlers:
            handler.addFilter(redactor)

    # httpx / openai client logging
    for name in ("httpx", "httpx2", "openai", "httpcore"):
        lg = logging.getLogger(name)
        lg.addFilter(redactor)
        for handler in lg.handlers:
            handler.addFilter(redactor)
