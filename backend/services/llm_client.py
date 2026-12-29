"""Unified async LLM client built on the OpenAI SDK (`AsyncOpenAI`).

Supports Groq, OpenAI, and any OpenAI-compatible chat completions endpoint:
- `generate_text(...)` for plain text responses
- `generate_json(...)` for Pydantic-validated structured JSON responses
- `list_models(...)` for model availability diagnostics

Features:
- `json_schema` structured outputs with automatic downgrade to `json_object`
  when rejected by the provider
- One repair retry on malformed JSON / schema mismatch, then `LLMResponseError`
- Retries with exponential backoff + jitter, honoring `Retry-After` on 429
- One-time fallback to `LLM_FALLBACK_MODEL` when the primary model exhausts retries
- Reasoning-model safe parameters (no unsupported params, generous
  `max_completion_tokens`, `<think>` / `reasoning_content` stripped)
- Typed exceptions mapped to HTTP status codes in routers
- Observability logging (model, latency_ms, attempts, tokens) without secrets
  or full user prompt text
"""

from __future__ import annotations

import asyncio
from contextvars import ContextVar
from datetime import datetime, timedelta, timezone
import json
import logging
import math
import random
import re
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Type, TypeVar

from openai import (
    APIConnectionError,
    APIStatusError,
    APITimeoutError,
    AsyncOpenAI,
    AuthenticationError,
    BadRequestError,
    PermissionDeniedError,
    RateLimitError,
)
from pydantic import BaseModel, ValidationError

from backend.config import get_settings

logger = logging.getLogger(__name__)

T = TypeVar("T", bound=BaseModel)

_THINK_BLOCK_RE = re.compile(r"<think>.*?</think>", re.DOTALL | re.IGNORECASE)
_CODE_FENCE_START_RE = re.compile(r"^```(?:json)?\s*", re.IGNORECASE)
_CODE_FENCE_END_RE = re.compile(r"\s*```$")


# ---------------------------------------------------------------------------
# Typed errors
# ---------------------------------------------------------------------------


class LLMError(Exception):
    """Base error for LLM client failures."""

    status_code: int = 502
    error_code: str = "llm_error"

    def __init__(self, message: str):
        super().__init__(message)
        self.message = message


class LLMNotConfigured(LLMError):
    """Raised when LLM_API_KEY is missing or placeholder."""

    status_code = 503
    error_code = "llm_not_configured"


class LLMAuthError(LLMError):
    """Raised when the LLM provider rejects the API key (401/403)."""

    status_code = 503
    error_code = "llm_auth_failed"


class LLMRateLimited(LLMError):
    """Raised when the LLM provider returns HTTP 429 after retries."""

    status_code = 429
    error_code = "llm_rate_limited"

    def __init__(
        self,
        message: str,
        retry_after: Optional[float] = None,
        *,
        is_daily_quota: bool = False,
    ):
        super().__init__(message)
        self.retry_after = retry_after
        self.is_daily_quota = is_daily_quota


class LLMBudgetExhausted(LLMError):
    """Raised when LLM_DAILY_CALL_BUDGET is reached for the current UTC day."""

    status_code = 503
    error_code = "llm_budget_exhausted"

    def __init__(self, message: str, retry_after: Optional[int] = None):
        super().__init__(message)
        self.retry_after = retry_after


class LLMTimeout(LLMError):
    """Raised when the LLM request times out after retries."""

    status_code = 504
    error_code = "llm_timeout"


class LLMResponseError(LLMError):
    """Raised when the LLM returns unusable or invalid JSON/content."""

    status_code = 502
    error_code = "llm_response_error"


class LLMSchemaRejected(LLMError):
    """Raised when provider rejects json_schema response_format (400).

    The caller should downgrade to json_object and cache that decision.
    If it escapes retry logic, it maps to HTTP 502 (internal signal).
    """

    status_code = 502
    error_code = "llm_response_error"


class LLMValidationFailed(LLMError):
    """Raised when generation fails schema validation (e.g. json_validate_failed).

    The caller should attempt ONE repair retry on the same model, then fallback.
    If it escapes retry logic, it maps to HTTP 502 (internal signal).
    """

    status_code = 502
    error_code = "llm_response_error"


# ---------------------------------------------------------------------------
# Shared rate-limit cooldown and schema-downgrade cache (process-wide)
# ---------------------------------------------------------------------------


class _LLMState:
    """Mutable LLM client state.

    The cooldown and schema-downgrade cache are process-wide. The concurrency
    semaphore is bound to the running event loop (an ``asyncio.Semaphore`` is
    tied to the loop that created it), so semaphores are created lazily per
    loop and keyed by loop id.
    """

    def __init__(self) -> None:
        self.cooldown_until_by_model: dict[str, float] = {}
        self.downgrade_cache: dict[tuple[str, str], bool] = {}
        self._semaphores: dict[int, asyncio.Semaphore] = {}
        self.daily_budget_day: str = ""
        self.daily_budget_used: int = 0
        self.tpm_windows: dict[str, list[tuple[float, int]]] = {}
        self.tpm_reset_overrides: dict[str, tuple[float, int]] = {}

    def _prune_tpm(self, model: str, now: float) -> list[tuple[float, int]]:
        cutoff = now - 60.0
        entries = [(ts, tok) for ts, tok in self.tpm_windows.get(model, []) if ts > cutoff]
        self.tpm_windows[model] = entries
        override = self.tpm_reset_overrides.get(model)
        if override is not None and override[0] <= now:
            self.tpm_reset_overrides.pop(model, None)
        return entries

    def record_tpm_usage(self, model: str, tokens: int, now: Optional[float] = None) -> None:
        if not model or tokens <= 0:
            return
        cur = time.monotonic() if now is None else now
        entries = self._prune_tpm(model, cur)
        entries.append((cur, int(tokens)))
        self.tpm_windows[model] = entries

    def record_tpm_from_headers(
        self,
        model: str,
        tpm_limit: int,
        remaining_tokens: int,
        reset_seconds: Optional[float] = None,
        now: Optional[float] = None,
    ) -> None:
        if not model or tpm_limit <= 0:
            return
        cur = time.monotonic() if now is None else now
        used = max(0, int(tpm_limit) - max(0, int(remaining_tokens)))
        wait = float(reset_seconds) if reset_seconds is not None else 60.0
        wait = max(0.1, min(wait, 60.0))
        self.tpm_reset_overrides[model] = (cur + wait, used)

    def tpm_used(self, model: str, now: Optional[float] = None) -> int:
        cur = time.monotonic() if now is None else now
        entries = self._prune_tpm(model, cur)
        total = sum(tok for _, tok in entries)
        override = self.tpm_reset_overrides.get(model)
        if override is not None and override[0] > cur:
            total = max(total, override[1])
        return total

    def tpm_wait_seconds(
        self,
        model: str,
        projected_tokens: int,
        tpm_limit: int,
        now: Optional[float] = None,
    ) -> float:
        if tpm_limit <= 0 or projected_tokens <= 0:
            return 0.0
        cur = time.monotonic() if now is None else now
        entries = self._prune_tpm(model, cur)
        win_sum = sum(tok for _, tok in entries)
        wait_needed = 0.0

        override = self.tpm_reset_overrides.get(model)
        if override is not None and override[0] > cur:
            if override[1] + projected_tokens > tpm_limit:
                wait_needed = max(wait_needed, override[0] - cur)

        if win_sum == 0 and wait_needed == 0.0:
            return 0.0
        if win_sum + projected_tokens > tpm_limit and win_sum > 0:
            # If the single call itself exceeds the entire window limit, don't deadlock.
            if projected_tokens > tpm_limit:
                return wait_needed
            freed = 0
            for ts, tok in sorted(entries, key=lambda x: x[0]):
                freed += tok
                if (win_sum - freed) + projected_tokens <= tpm_limit:
                    wait_needed = max(wait_needed, max(0.0, (ts + 60.0) - cur))
                    break
        return wait_needed

    def _roll_budget_day(self) -> str:
        today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        if self.daily_budget_day != today:
            self.daily_budget_day = today
            self.daily_budget_used = 0
        return today

    def check_and_consume_budget(self, limit: int) -> None:
        today = self._roll_budget_day()
        if limit > 0 and self.daily_budget_used >= limit:
            now = datetime.now(timezone.utc)
            nxt = (now + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
            retry_after = max(1, int((nxt - now).total_seconds()) + 1)
            raise LLMBudgetExhausted(
                f"LLM daily call budget exhausted ({self.daily_budget_used}/{limit} for {today} UTC).",
                retry_after=retry_after,
            )
        self.daily_budget_used += 1

    def budget_status(self, limit: int) -> Dict[str, Any]:
        today = self._roll_budget_day()
        return {
            "used": self.daily_budget_used,
            "limit": limit,
            "utc_day": today,
        }

    def _semaphore_for_loop(self) -> asyncio.Semaphore:
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            loop = None
        key = id(loop) if loop is not None else 0
        sem = self._semaphores.get(key)
        if sem is None:
            settings = get_settings()
            sem = asyncio.Semaphore(settings.LLM_MAX_CONCURRENCY)
            self._semaphores[key] = sem
        return sem

    def set_cooldown(self, model: str, retry_after: Optional[float]) -> None:
        """Set a per-model cooldown timestamp so concurrent callers wait or fall back."""
        delay = min(retry_after, 60.0) if retry_after is not None else 5.0
        self.cooldown_until_by_model[model] = time.monotonic() + max(0.0, delay)

    def cooldown_remaining(self, model: Optional[str] = None) -> float:
        """Return seconds remaining in cooldown for a model (or max across models if None)."""
        now = time.monotonic()
        if model is not None:
            return max(0.0, self.cooldown_until_by_model.get(model, 0.0) - now)
        if not self.cooldown_until_by_model:
            return 0.0
        return max(0.0, max(self.cooldown_until_by_model.values()) - now)

    def is_downgraded(self, model: str, schema_name: str) -> bool:
        """Check if (model, schema_name) has been cached as schema-downgraded."""
        return self.downgrade_cache.get((model, schema_name), False)

    def mark_downgraded(self, model: str, schema_name: str) -> None:
        """Cache that (model, schema_name) requires json_object instead of json_schema."""
        self.downgrade_cache[(model, schema_name)] = True

    def reset(self) -> None:
        """Clear all mutable state."""
        self.cooldown_until_by_model.clear()
        self.downgrade_cache.clear()
        self._semaphores.clear()
        self.daily_budget_day = ""
        self.daily_budget_used = 0
        self.tpm_windows.clear()
        self.tpm_reset_overrides.clear()


# Single shared state instance.
_state = _LLMState()

_last_call_meta: ContextVar[Optional[Dict[str, Any]]] = ContextVar("_last_call_meta", default=None)


def get_last_call_metadata() -> Dict[str, Any]:
    """Return metadata (model_used, fallback_used) from the most recent LLM call in this task."""
    meta = _last_call_meta.get()
    if meta is None:
        return {"model_used": None, "fallback_used": False}
    return dict(meta)


class LLMMetrics:
    """Resettable LLM client metrics for observability and verify_all reporting.

    Tracks: calls, tokens (prompt/completion/total), 429s, fallbacks,
    downgrades, cache hits, and last-seen per-model rate-limit headers.
    """

    def __init__(self) -> None:
        self.calls: int = 0
        self.tokens: int = 0
        self.estimated_prompt_tokens: int = 0
        self.estimated_completion_tokens: int = 0
        self.actual_prompt_tokens: int = 0
        self.actual_completion_tokens: int = 0
        self.rate_limited_count: int = 0
        self.fallback_count: int = 0
        self.schema_downgrade_count: int = 0
        self.cache_hits: int = 0
        self.last_rate_limits: Dict[str, Dict[str, Any]] = {}

    def reset(self) -> None:
        """Reset all counters and rate-limit snapshots."""
        self.calls = 0
        self.tokens = 0
        self.estimated_prompt_tokens = 0
        self.estimated_completion_tokens = 0
        self.actual_prompt_tokens = 0
        self.actual_completion_tokens = 0
        self.rate_limited_count = 0
        self.fallback_count = 0
        self.schema_downgrade_count = 0
        self.cache_hits = 0
        self.last_rate_limits.clear()

    def record_rate_limits(self, model: str, info: Dict[str, Any]) -> None:
        """Store last-seen rate-limit header values for a model (no secrets)."""
        if not model or not info:
            return
        entry = dict(self.last_rate_limits.get(model, {}))
        entry.update(info)
        entry["updated_at"] = datetime.now(timezone.utc).isoformat()
        self.last_rate_limits[model] = entry

    def rate_limit_snapshot(self) -> Dict[str, Dict[str, Any]]:
        """Return a copy of last-seen per-model rate-limit header state."""
        return {m: dict(v) for m, v in self.last_rate_limits.items()}

    def snapshot(self) -> Dict[str, int]:
        """Return a copy of all numeric counters as a dict."""
        return {
            "calls": self.calls,
            "tokens": self.tokens,
            "estimated_prompt_tokens": self.estimated_prompt_tokens,
            "estimated_completion_tokens": self.estimated_completion_tokens,
            "actual_prompt_tokens": self.actual_prompt_tokens,
            "actual_completion_tokens": self.actual_completion_tokens,
            "rate_limited_count": self.rate_limited_count,
            "fallback_count": self.fallback_count,
            "schema_downgrade_count": self.schema_downgrade_count,
            "cache_hits": self.cache_hits,
        }


def estimate_prompt_tokens(messages: List[Dict[str, str]]) -> int:
    """Estimate prompt tokens using ceil(prompt_chars / 3.5)."""
    total_chars = sum(len(str(m.get("content", ""))) for m in messages)
    return math.ceil(total_chars / 3.5) if total_chars > 0 else 0


def estimate_call_tokens(
    messages: List[Dict[str, str]],
    max_completion_tokens: int,
) -> int:
    """Estimate total tokens for pacing: ceil(prompt_chars / 3.5) + max_completion_tokens."""
    return estimate_prompt_tokens(messages) + max(0, int(max_completion_tokens))


def record_token_estimate(
    est_prompt: int,
    est_completion: int,
    act_prompt: int,
    act_completion: int,
) -> None:
    """Record estimated vs actual prompt/completion token counts."""
    _metrics.estimated_prompt_tokens += max(0, int(est_prompt))
    _metrics.estimated_completion_tokens += max(0, int(est_completion))
    _metrics.actual_prompt_tokens += max(0, int(act_prompt))
    _metrics.actual_completion_tokens += max(0, int(act_completion))


# Single shared metrics instance.
_metrics = LLMMetrics()


def reset_llm_state() -> None:
    """Reset all mutable LLM client state (cooldowns, downgrade cache, semaphores, metrics).

    Tests call this between runs so state from one test (e.g. a 429 cooldown or
    a cached schema downgrade) cannot leak into another test or into a verify_all
    subprocess.
    """
    _state.reset()
    _metrics.reset()
    _last_call_meta.set(None)


def get_llm_metrics() -> LLMMetrics:
    """Return the shared LLM metrics instance (for testing / verify_all reporting)."""
    return _metrics


def get_rate_limit_status() -> Dict[str, Dict[str, Any]]:
    """Return last-seen rate-limit header data per model (for /api/readyz)."""
    return _metrics.rate_limit_snapshot()


def get_daily_budget_status() -> Dict[str, Any]:
    """Return current UTC-day LLM call budget usage and configured limit."""
    return _state.budget_status(get_settings().LLM_DAILY_CALL_BUDGET)


def record_llm_call(tokens: int = 0) -> None:
    """Record a successful LLM call."""
    _metrics.calls += 1
    _metrics.tokens += tokens


def record_llm_429() -> None:
    """Record an LLM rate-limit (429) event."""
    _metrics.rate_limited_count += 1


def record_llm_fallback() -> None:
    """Record an LLM fallback to the fallback model."""
    _metrics.fallback_count += 1


def record_llm_downgrade() -> None:
    """Record an LLM schema downgrade (json_schema -> json_object)."""
    _metrics.schema_downgrade_count += 1


def record_llm_cache_hit() -> None:
    """Record an LLM schema-downgrade cache hit."""
    _metrics.cache_hits += 1


def _get_semaphore() -> asyncio.Semaphore:
    """Return (or create) the concurrency semaphore for the running loop."""
    return _state._semaphore_for_loop()


def _set_cooldown(retry_after: Optional[float], model: Optional[str] = None) -> None:
    """Set a per-model cooldown timestamp so concurrent callers wait or fall back."""
    target = model or get_settings().LLM_MODEL
    _state.set_cooldown(target, retry_after)


def _get_cooldown_remaining(model: Optional[str] = None) -> float:
    """Return seconds remaining in cooldown for a model (or max across models if None)."""
    return _state.cooldown_remaining(model)


def _is_downgraded(model: str, schema_name: str) -> bool:
    """Check if (model, schema_name) has been cached as schema-downgraded."""
    return _state.is_downgraded(model, schema_name)


def _mark_downgraded(model: str, schema_name: str) -> None:
    """Cache that (model, schema_name) requires json_object instead of json_schema."""
    _state.mark_downgraded(model, schema_name)


def to_strict_json_schema(schema: Type[BaseModel]) -> Dict[str, Any]:
    """Produce a provider-compatible strict JSON schema from a Pydantic model.

    - additionalProperties: false on every object
    - all properties listed in `required`
    - unsupported keywords removed (minimum/maximum/default/format/pattern)
    - Literal enums preserved
    - $defs inlined if needed
    """
    raw = schema.model_json_schema()
    strict = _make_strict_schema(raw)

    # Remove unsupported keywords at all levels
    def _strip_unsupported(node: Any) -> Any:
        if isinstance(node, dict):
            out = {}
            for k, v in node.items():
                if k in (
                    "minimum",
                    "maximum",
                    "minLength",
                    "maxLength",
                    "minItems",
                    "maxItems",
                    "default",
                    "format",
                    "pattern",
                    "examples",
                    "title",
                ):
                    continue
                out[k] = _strip_unsupported(v)
            return out
        if isinstance(node, list):
            return [_strip_unsupported(item) for item in node]
        return node

    return _strip_unsupported(strict)


def _build_json_schema_format(schema: Type[BaseModel]) -> Dict[str, Any]:
    raw_schema = to_strict_json_schema(schema)
    return {
        "type": "json_schema",
        "json_schema": {
            "name": schema.__name__,
            "strict": True,
            "schema": raw_schema,
        },
    }


_LLM_CAPABILITIES_CACHE: Optional[Dict[str, str]] = None


def _load_llm_capabilities() -> Dict[str, str]:
    """Load model -> default json mode mapping from backend/data/llm_capabilities.json.

    A model mapped to "json_object" skips the strict json_schema request
    entirely (avoiding a wasted provider 400 on models that reject it) while
    the runtime json_schema->json_object downgrade remains as a safety net for
    any other model.
    """
    global _LLM_CAPABILITIES_CACHE
    if _LLM_CAPABILITIES_CACHE is not None:
        return _LLM_CAPABILITIES_CACHE
    path = Path(__file__).resolve().parent.parent / "data" / "llm_capabilities.json"
    try:
        _LLM_CAPABILITIES_CACHE = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        _LLM_CAPABILITIES_CACHE = {}
    return _LLM_CAPABILITIES_CACHE


def get_effective_json_mode(model: Optional[str]) -> str:
    """Return the effective JSON mode for a model.

    Returns "json_object" if the model is mapped in llm_capabilities.json
    (e.g. models known to reject strict json_schema), otherwise falls back to
    the configured LLM_JSON_MODE so the runtime downgrade safety net applies.
    """
    settings = get_settings()
    effective_model = model or settings.LLM_MODEL
    mode = settings.LLM_JSON_MODE
    capabilities = _load_llm_capabilities()
    mapped = capabilities.get(effective_model)
    if mapped in ("json_schema", "json_object"):
        mode = mapped
    return mode


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def is_reasoning_model(model_name: str) -> bool:
    """Return True if the model behaves as a reasoning model."""
    lower = (model_name or "").lower()
    return any(
        token in lower for token in ("gpt-oss", "o1", "o3", "o4", "deepseek-r1", "qwq", "-r1")
    )


def _strip_reasoning_and_fences(text: str) -> str:
    """Remove <think>...</think> blocks and markdown code fences."""
    cleaned = _THINK_BLOCK_RE.sub("", text or "").strip()
    cleaned = _CODE_FENCE_START_RE.sub("", cleaned)
    cleaned = _CODE_FENCE_END_RE.sub("", cleaned)
    return cleaned.strip()


def _make_strict_schema(node: Any) -> Any:
    """Recursively add additionalProperties=False to object schemas for strict json_schema."""
    if isinstance(node, dict):
        out = {k: _make_strict_schema(v) for k, v in node.items()}
        if out.get("type") == "object" or "properties" in out:
            out.setdefault("additionalProperties", False)
            # Strict mode requires every property key to be listed in `required`
            if "properties" in out:
                out["required"] = list(out["properties"].keys())
        return out
    if isinstance(node, list):
        return [_make_strict_schema(item) for item in node]
    return node


def _is_daily_quota_error(exc: Exception) -> bool:
    """Return True if a 429 error message indicates a daily request cap (RPD)."""
    msg = str(exc or "").lower()
    return "requests per day" in msg or "rpd" in msg


_DURATION_PART_RE = re.compile(r"(\d+(?:\.\d+)?)(ms|h|m|s)")


def parse_duration_seconds(value: Any) -> Optional[float]:
    """Parse numeric seconds or compound Go-style durations (e.g. '2m59.56s', '250ms', '1h2m3s')."""
    if value is None:
        return None
    s = str(value).strip().lower()
    if not s:
        return None
    try:
        num = float(s)
        return num if num >= 0 else None
    except ValueError:
        pass
    pos = 0
    total = 0.0
    for m in _DURATION_PART_RE.finditer(s):
        if m.start() != pos:
            return None
        amount = float(m.group(1))
        unit = m.group(2)
        if unit == "ms":
            total += amount / 1000.0
        elif unit == "s":
            total += amount
        elif unit == "m":
            total += amount * 60.0
        elif unit == "h":
            total += amount * 3600.0
        pos = m.end()
    if pos == 0 or pos != len(s):
        return None
    return total


def _extract_rate_limit_headers(headers: Any) -> Dict[str, Any]:
    """Parse standard rate-limit headers case-insensitively from an HTTP headers mapping."""
    if not headers:
        return {}
    lower_map = {str(k).lower(): v for k, v in headers.items()}
    out: Dict[str, Any] = {}
    for hdr, field_name in (
        ("x-ratelimit-limit-requests", "limit_requests"),
        ("x-ratelimit-limit-tokens", "limit_tokens"),
        ("x-ratelimit-remaining-requests", "remaining_requests"),
        ("x-ratelimit-remaining-tokens", "remaining_tokens"),
    ):
        val = lower_map.get(hdr)
        if val is not None:
            try:
                out[field_name] = int(float(str(val).strip()))
            except (TypeError, ValueError):
                pass
    for hdr, str_field, sec_field in (
        ("x-ratelimit-reset-requests", "reset_requests", "reset_requests_seconds"),
        ("x-ratelimit-reset-tokens", "reset_tokens", "reset_tokens_seconds"),
    ):
        raw_reset = lower_map.get(hdr)
        if raw_reset is not None:
            out[str_field] = str(raw_reset).strip()[:64]
            parsed_sec = parse_duration_seconds(raw_reset)
            if parsed_sec is not None:
                out[sec_field] = parsed_sec
    retry_after = lower_map.get("retry-after")
    if retry_after is not None:
        parsed_ra = parse_duration_seconds(retry_after)
        if parsed_ra is not None:
            out["retry_after"] = max(0.0, min(parsed_ra, 3600.0))
    return out


async def _create_completion_with_headers(
    client: Any,
    **kwargs: Any,
) -> tuple[Any, Dict[str, Any]]:
    """Call chat completions via with_raw_response.create to capture HTTP response headers.

    Falls back to .create() only for lightweight test stubs that omit with_raw_response.
    """
    completions = client.chat.completions
    raw_api = getattr(completions, "with_raw_response", None)
    if raw_api is not None and callable(getattr(raw_api, "create", None)):
        raw_resp = await raw_api.create(**kwargs)
        headers = getattr(raw_resp, "headers", None) or {}
        resp = raw_resp.parse() if callable(getattr(raw_resp, "parse", None)) else raw_resp
        return resp, dict(headers)
    resp = await completions.create(**kwargs)
    headers = getattr(resp, "headers", None) or {}
    return resp, dict(headers)


def _record_headers_from_obj(model: str, obj: Any) -> Dict[str, Any]:
    """Extract and record rate-limit headers from an SDK response, headers dict, or exception."""
    if isinstance(obj, dict):
        headers = obj
    else:
        headers = getattr(obj, "headers", None)
        if headers is None:
            raw_resp = getattr(obj, "response", None) or getattr(obj, "_raw_response", None)
            headers = getattr(raw_resp, "headers", None) if raw_resp is not None else None
    info = _extract_rate_limit_headers(headers)
    if info:
        _metrics.record_rate_limits(model, info)
    return info


def _extract_retry_after(exc: Exception) -> Optional[float]:
    """Extract Retry-After delay in seconds from an OpenAI SDK exception if present."""
    resp = getattr(exc, "response", None)
    if resp is None:
        return None
    info = _extract_rate_limit_headers(getattr(resp, "headers", None))
    return info.get("retry_after")


_MAX_LOG_MSG_CHARS = 200


def _redact_message(msg: str) -> str:
    """Truncate and redact a provider error message for safe logging.

    Never include prompt text or secret values; keep only a short prefix so
    the error class/type is still diagnosable.
    """
    cleaned = (msg or "").replace("\n", " ")[:_MAX_LOG_MSG_CHARS]
    if len(msg or "") > _MAX_LOG_MSG_CHARS:
        cleaned += "..."
    return cleaned


def _is_schema_rejection(exc: Exception) -> bool:
    """Return True if a 400/422 error indicates json_schema response_format is unsupported."""
    if isinstance(exc, BadRequestError) or (
        isinstance(exc, APIStatusError) and exc.status_code in (400, 422)
    ):
        msg = str(exc).lower()
        return any(
            kw in msg for kw in ("json_schema", "response_format", "schema", "strict", "structured")
        )
    return False


def make_async_client(timeout: Optional[float] = None) -> AsyncOpenAI:
    """Create an AsyncOpenAI client configured from current settings."""
    settings = get_settings()
    if not settings.has_llm:
        raise LLMNotConfigured("LLM API is not configured. Set LLM_API_KEY.")
    return AsyncOpenAI(
        api_key=settings.LLM_API_KEY.get_secret_value(),
        base_url=settings.LLM_BASE_URL.rstrip("/"),
        timeout=timeout if timeout is not None else settings.LLM_TIMEOUT_SECONDS,
        max_retries=0,  # retries are managed explicitly by llm_client
    )


def _build_completion_kwargs(
    *,
    model: str,
    messages: List[Dict[str, str]],
    temperature: float,
    max_tokens: int,
    response_format: Optional[Dict[str, Any]],
    reasoning_effort: str,
) -> Dict[str, Any]:
    kwargs: Dict[str, Any] = {
        "model": model,
        "messages": messages,
    }
    if is_reasoning_model(model):
        kwargs["max_completion_tokens"] = max(max_tokens, 2048)
        if reasoning_effort and reasoning_effort != "none":
            kwargs["reasoning_effort"] = reasoning_effort
    else:
        kwargs["max_completion_tokens"] = max_tokens
        kwargs["temperature"] = temperature

    if response_format is not None:
        kwargs["response_format"] = response_format
    return kwargs


async def _call_once_with_retries(
    *,
    client: AsyncOpenAI,
    model: str,
    messages: List[Dict[str, str]],
    temperature: float,
    max_tokens: int,
    response_format: Optional[Dict[str, Any]],
    reasoning_effort: str,
    max_retries: int,
    schema_name: Optional[str] = None,
    allow_wait: bool = False,
) -> tuple[str, int, Dict[str, int], Optional[Dict[str, Any]]]:
    """Execute chat completion with backoff+jitter retries and schema downgrade.

    Acquires the shared concurrency semaphore, checks the shared 429 cooldown
    and daily UTC call budget, and caches schema-downgrade decisions per
    (model, schema_name).

    Returns:
        (content, attempts_used, token_usage, effective_response_format)
    """
    semaphore = _get_semaphore()
    async with semaphore:
        attempts = 0
        active_format = response_format
        total_attempts = 1 + max(0, max_retries)
        last_exc: Optional[Exception] = None
        settings = get_settings()
        max_wait = settings.LLM_MAX_WAIT_SECONDS

        # Check per-model cooldown before starting (user-facing calls fail fast if > max_wait)
        cooldown_remaining = _get_cooldown_remaining(model)
        if cooldown_remaining > 0:
            if not allow_wait and cooldown_remaining > max_wait:
                raise LLMRateLimited(
                    f"LLM cooldown for model={model} {cooldown_remaining:.1f}s exceeds max wait {max_wait}s",
                    retry_after=cooldown_remaining,
                )
            logger.warning(
                "LLM cooldown active for model=%s; waiting %.2fs before call",
                model,
                cooldown_remaining,
            )
            await asyncio.sleep(cooldown_remaining)

        # Check downgrade cache: if (model, schema_name) was previously downgraded,
        # start with json_object instead of json_schema
        if (
            active_format is not None
            and active_format.get("type") == "json_schema"
            and schema_name is not None
            and _is_downgraded(model, schema_name)
        ):
            record_llm_cache_hit()
            logger.info(
                "Using cached json_object downgrade for model=%s schema=%s",
                model,
                schema_name,
            )
            active_format = {"type": "json_object"}

        while attempts < total_attempts:
            _state.check_and_consume_budget(settings.LLM_DAILY_CALL_BUDGET)
            attempts += 1
            kwargs = _build_completion_kwargs(
                model=model,
                messages=messages,
                temperature=temperature,
                max_tokens=max_tokens,
                response_format=active_format,
                reasoning_effort=reasoning_effort,
            )
            try:
                resp, raw_headers = await _create_completion_with_headers(client, **kwargs)
                _record_headers_from_obj(model, raw_headers or resp)
                choice = resp.choices[0] if resp.choices else None
                raw_content = getattr(getattr(choice, "message", None), "content", None)
                if not raw_content or not str(raw_content).strip():
                    raise LLMResponseError("LLM returned empty message content")
                content = _THINK_BLOCK_RE.sub("", str(raw_content)).strip()
                if not content:
                    raise LLMResponseError("LLM returned only reasoning tokens with no content")

                usage_obj = getattr(resp, "usage", None)
                usage = {
                    "prompt_tokens": int(getattr(usage_obj, "prompt_tokens", 0) or 0),
                    "completion_tokens": int(getattr(usage_obj, "completion_tokens", 0) or 0),
                    "total_tokens": int(getattr(usage_obj, "total_tokens", 0) or 0),
                }
                est_total = estimate_call_tokens(messages, kwargs["max_completion_tokens"])
                _state.record_tpm_usage(model, usage["total_tokens"] or est_total)
                return content, attempts, usage, active_format

            except (AuthenticationError, PermissionDeniedError) as exc:
                status = getattr(exc, "status_code", 401)
                logger.error(
                    "LLM authentication failed (status=%s, model=%s) — LLM_API_KEY is invalid or revoked",
                    status,
                    model,
                )
                raise LLMAuthError(
                    "LLM provider rejected the API key. Verify LLM_API_KEY is valid and active."
                ) from exc

            except BadRequestError as exc:
                error_msg = str(exc).lower()
                # Check for schema/response_format rejection
                if (
                    active_format is not None
                    and active_format.get("type") == "json_schema"
                    and _is_schema_rejection(exc)
                ):
                    logger.warning(
                        "Provider rejected json_schema response_format for model=%s "
                        "(provider_error=%s, status=%s, message=%s); "
                        "downgrading to json_object",
                        model,
                        type(exc).__name__,
                        getattr(exc, "status_code", None),
                        _redact_message(str(exc)),
                    )
                    if schema_name is not None:
                        _mark_downgraded(model, schema_name)
                        record_llm_downgrade()
                    active_format = {"type": "json_object"}
                    attempts -= 1
                    total_attempts = max(total_attempts, attempts + 1)
                    continue
                # Check for validation failure (json_validate_failed with failed_generation)
                if "json_validate_failed" in error_msg or "failed_generation" in error_msg:
                    raise LLMValidationFailed(
                        f"LLM generation failed schema validation: {exc}"
                    ) from exc
                raise LLMResponseError(f"LLM bad request: {exc}") from exc

            except RateLimitError as exc:
                last_exc = exc
                record_llm_429()
                header_info = _record_headers_from_obj(model, exc)
                retry_after = header_info.get("retry_after")
                is_daily = _is_daily_quota_error(exc)
                _set_cooldown(retry_after, model=model)
                if is_daily:
                    logger.warning(
                        "LLM daily quota (RPD) exhausted for model=%s; skipping retries on this model",
                        model,
                    )
                    raise LLMRateLimited(
                        f"LLM daily quota exhausted for model={model}: {_redact_message(str(exc))}",
                        retry_after=retry_after,
                        is_daily_quota=True,
                    ) from exc
                # Track TPM pacing on real 429 headers
                if "remaining_tokens" in header_info and settings.LLM_TPM_LIMIT > 0:
                    _state.record_tpm_from_headers(
                        model,
                        settings.LLM_TPM_LIMIT,
                        header_info["remaining_tokens"],
                        header_info.get("reset_tokens_seconds")
                        or header_info.get("retry_after")
                        or 60.0,
                    )
                max_wait = get_settings().LLM_MAX_WAIT_SECONDS
                delay = (
                    retry_after
                    if retry_after is not None
                    else (0.5 * (2 ** (attempts - 1))) + random.uniform(0.0, 0.25)
                )
                if delay > max_wait and not allow_wait:
                    raise LLMRateLimited(
                        f"LLM rate limited; max wait {max_wait}s exceeded",
                        retry_after=retry_after,
                    ) from exc
                if attempts >= total_attempts:
                    break
                logger.warning(
                    "LLM rate limited (model=%s, attempt=%d/%d); sleeping %.2fs",
                    model,
                    attempts,
                    total_attempts,
                    delay,
                )
                await asyncio.sleep(delay)

            except APITimeoutError as exc:
                last_exc = exc
                if attempts >= total_attempts:
                    break
                delay = (0.5 * (2 ** (attempts - 1))) + random.uniform(0.0, 0.25)
                logger.warning(
                    "LLM timeout (model=%s, attempt=%d/%d); retrying in %.2fs",
                    model,
                    attempts,
                    total_attempts,
                    delay,
                )
                await asyncio.sleep(delay)

            except APIConnectionError as exc:
                last_exc = exc
                if attempts >= total_attempts:
                    break
                delay = (0.5 * (2 ** (attempts - 1))) + random.uniform(0.0, 0.25)
                logger.warning(
                    "LLM connection error (model=%s, attempt=%d/%d); retrying in %.2fs",
                    model,
                    attempts,
                    total_attempts,
                    delay,
                )
                await asyncio.sleep(delay)

            except APIStatusError as exc:
                if (
                    active_format is not None
                    and active_format.get("type") == "json_schema"
                    and _is_schema_rejection(exc)
                ):
                    logger.warning(
                        "Provider rejected json_schema response_format "
                        "(status=%s, provider_error=%s, message=%s); "
                        "downgrading to json_object",
                        exc.status_code,
                        type(exc).__name__,
                        _redact_message(str(exc)),
                    )
                    if schema_name is not None:
                        _mark_downgraded(model, schema_name)
                        record_llm_downgrade()
                    active_format = {"type": "json_object"}
                    attempts -= 1
                    total_attempts = max(total_attempts, attempts + 1)
                    continue
                last_exc = exc
                if exc.status_code >= 500 and attempts < total_attempts:
                    delay = (0.5 * (2 ** (attempts - 1))) + random.uniform(0.0, 0.25)
                    await asyncio.sleep(delay)
                    continue
                if exc.status_code in (401, 403):
                    logger.error(
                        "LLM authentication failed (status=%s, model=%s) — LLM_API_KEY is invalid or revoked",
                        exc.status_code,
                        model,
                    )
                    raise LLMAuthError(
                        "LLM provider rejected the API key. Verify LLM_API_KEY is valid and active."
                    ) from exc
                if exc.status_code == 429:
                    record_llm_429()
                    header_info = _record_headers_from_obj(model, exc)
                    retry_after = header_info.get("retry_after")
                    _set_cooldown(retry_after, model=model)
                    if "remaining_tokens" in header_info and settings.LLM_TPM_LIMIT > 0:
                        _state.record_tpm_from_headers(
                            model,
                            settings.LLM_TPM_LIMIT,
                            header_info["remaining_tokens"],
                            header_info.get("reset_tokens_seconds")
                            or header_info.get("retry_after")
                            or 60.0,
                        )
                    raise LLMRateLimited(
                        f"LLM rate limited: {exc}",
                        retry_after=retry_after,
                        is_daily_quota=_is_daily_quota_error(exc),
                    ) from exc
                raise LLMResponseError(f"LLM API error ({exc.status_code}): {exc}") from exc

    if isinstance(last_exc, RateLimitError):
        raise LLMRateLimited(
            f"LLM rate limited after {attempts} attempts: {last_exc}",
            retry_after=_extract_retry_after(last_exc),
        ) from last_exc
    if isinstance(last_exc, APITimeoutError):
        raise LLMTimeout(f"LLM timed out after {attempts} attempts: {last_exc}") from last_exc
    if isinstance(last_exc, LLMError):
        raise last_exc
    raise LLMResponseError(f"LLM request failed after {attempts} attempts: {last_exc}")


async def _run_with_fallback(
    *,
    messages: List[Dict[str, str]],
    temperature: float,
    max_tokens: int,
    response_format: Optional[Dict[str, Any]],
    model: Optional[str],
    client: Optional[AsyncOpenAI],
    schema_name: Optional[str] = None,
    reasoning_effort: Optional[str] = None,
    allow_wait: bool = False,
) -> tuple[str, str, int, Dict[str, int], Optional[Dict[str, Any]]]:
    """Run primary model with retries, then one-time fallback to LLM_FALLBACK_MODEL."""
    settings = get_settings()
    primary_model = model or settings.LLM_MODEL
    fallback_model = settings.LLM_FALLBACK_MODEL
    own_client = client is None
    active_client = client or make_async_client()

    start = time.monotonic()
    total_attempts = 0
    has_fallback = bool(fallback_model and fallback_model != primary_model)
    est_prompt_tok = estimate_prompt_tokens(messages)
    est_primary_comp = max(max_tokens, 2048) if is_reasoning_model(primary_model) else max_tokens
    est_primary_total = est_prompt_tok + est_primary_comp
    skip_primary_for_tpm = False
    tpm_switch_reason: Optional[LLMRateLimited] = None
    no_fallback_rate_limit = False

    try:
        # TPM-aware pacing before primary call
        if settings.LLM_TPM_LIMIT > 0:
            p_wait = _state.tpm_wait_seconds(
                primary_model, est_primary_total, settings.LLM_TPM_LIMIT
            )
            if p_wait > 0:
                if allow_wait:
                    if p_wait > settings.LLM_MAX_WAIT_SECONDS:
                        raise LLMRateLimited(
                            f"LLM TPM wait {p_wait:.1f}s exceeds max wait {settings.LLM_MAX_WAIT_SECONDS}s",
                            retry_after=p_wait,
                        )
                    logger.info(
                        "TPM pacing (background) model=%s wait=%.2fs est_tokens=%d",
                        primary_model,
                        p_wait,
                        est_primary_total,
                    )
                    await asyncio.sleep(p_wait)
                elif p_wait <= settings.LLM_USER_MAX_WAIT_SECONDS:
                    logger.info(
                        "TPM pacing (user) model=%s wait=%.2fs est_tokens=%d",
                        primary_model,
                        p_wait,
                        est_primary_total,
                    )
                    await asyncio.sleep(p_wait)
                else:
                    if has_fallback:
                        fb_comp = (
                            max(max_tokens, 2048)
                            if is_reasoning_model(fallback_model)
                            else max_tokens
                        )
                        fb_wait = _state.tpm_wait_seconds(
                            fallback_model, est_prompt_tok + fb_comp, settings.LLM_TPM_LIMIT
                        )
                        fb_cd = _get_cooldown_remaining(fallback_model)
                        if fb_cd == 0.0 and fb_wait <= settings.LLM_USER_MAX_WAIT_SECONDS:
                            if fb_wait > 0:
                                await asyncio.sleep(fb_wait)
                            skip_primary_for_tpm = True
                            tpm_switch_reason = LLMRateLimited(
                                f"Primary TPM wait {p_wait:.1f}s exceeds user limit "
                                f"{settings.LLM_USER_MAX_WAIT_SECONDS}s; routing to fallback",
                                retry_after=p_wait,
                            )
                        else:
                            shortest = min(p_wait, max(fb_wait, fb_cd))
                            no_fallback_rate_limit = True
                            raise LLMRateLimited(
                                f"Both models TPM-saturated ({primary_model}, {fallback_model}); "
                                f"retry after {shortest:.1f}s",
                                retry_after=shortest,
                            )
                    else:
                        no_fallback_rate_limit = True
                        raise LLMRateLimited(
                            f"LLM TPM wait {p_wait:.1f}s exceeds user limit "
                            f"{settings.LLM_USER_MAX_WAIT_SECONDS}s",
                            retry_after=p_wait,
                        )

        if skip_primary_for_tpm and tpm_switch_reason is not None:
            raise tpm_switch_reason

        # If primary is cooling down beyond max_wait (or any cooldown when fallback is ready),
        # jump straight to fallback instead of sleeping or failing early.
        primary_cd = _get_cooldown_remaining(primary_model)
        if primary_cd > 0 and has_fallback:
            fb_cd = _get_cooldown_remaining(fallback_model)
            if (
                fb_cd > 0
                and not allow_wait
                and min(primary_cd, fb_cd) > settings.LLM_MAX_WAIT_SECONDS
            ):
                shortest = min(primary_cd, fb_cd)
                no_fallback_rate_limit = True
                raise LLMRateLimited(
                    f"Both LLM models cooling down (shortest={shortest:.1f}s > max_wait={settings.LLM_MAX_WAIT_SECONDS}s)",
                    retry_after=shortest,
                )
            if fb_cd == 0.0 and (primary_cd > settings.LLM_MAX_WAIT_SECONDS or not allow_wait):
                raise LLMRateLimited(
                    f"Primary model={primary_model} cooling down ({primary_cd:.1f}s); trying fallback",
                    retry_after=primary_cd,
                )

        content, attempts, usage, eff_fmt = await _call_once_with_retries(
            client=active_client,
            model=primary_model,
            messages=messages,
            temperature=temperature,
            max_tokens=max_tokens,
            response_format=response_format,
            reasoning_effort=reasoning_effort or settings.LLM_REASONING_EFFORT,
            max_retries=settings.LLM_MAX_RETRIES,
            schema_name=schema_name,
            allow_wait=allow_wait,
        )
        total_attempts += attempts
        latency_ms = int((time.monotonic() - start) * 1000)
        # Record metrics & metadata
        record_llm_call(usage["total_tokens"])
        record_token_estimate(
            est_prompt_tok, est_primary_comp, usage["prompt_tokens"], usage["completion_tokens"]
        )
        _last_call_meta.set({"model_used": primary_model, "fallback_used": False})
        logger.info(
            "LLM call completed model=%s latency_ms=%d attempts=%d "
            "est_prompt_tokens=%d actual_prompt_tokens=%d "
            "est_completion_tokens=%d actual_completion_tokens=%d total_tokens=%d",
            primary_model,
            latency_ms,
            total_attempts,
            est_prompt_tok,
            usage["prompt_tokens"],
            est_primary_comp,
            usage["completion_tokens"],
            usage["total_tokens"],
        )
        return content, primary_model, total_attempts, usage, eff_fmt

    except (LLMAuthError, LLMNotConfigured, LLMBudgetExhausted):
        raise

    except LLMResponseError:
        # Unrelated 400 or other response error: no fallback (B2.iii)
        raise

    except LLMError as primary_err:
        # Check if this is a validation failure that deserves a repair retry
        if isinstance(primary_err, LLMValidationFailed):
            logger.warning(
                "Primary model=%s validation failed (%s); attempting repair retry on same model",
                primary_model,
                type(primary_err).__name__,
            )
            repair_messages = messages + [
                {
                    "role": "user",
                    "content": (
                        "Your previous response failed schema validation. "
                        "Return ONLY a corrected JSON object matching the schema."
                    ),
                },
            ]
            try:
                content, rb_attempts, usage, eff_fmt = await _call_once_with_retries(
                    client=active_client,
                    model=primary_model,
                    messages=repair_messages,
                    temperature=temperature,
                    max_tokens=max_tokens,
                    response_format=response_format,
                    reasoning_effort=reasoning_effort or settings.LLM_REASONING_EFFORT,
                    max_retries=0,
                    schema_name=schema_name,
                )
                total_attempts += rb_attempts
                record_llm_call(usage["total_tokens"])
                _last_call_meta.set({"model_used": primary_model, "fallback_used": False})
                latency_ms = int((time.monotonic() - start) * 1000)
                logger.info(
                    "LLM repair retry completed model=%s latency_ms=%d attempts=%d",
                    primary_model,
                    latency_ms,
                    rb_attempts,
                )
                return content, primary_model, total_attempts, usage, eff_fmt
            except LLMError:
                # Repair failed; fall through to fallback below
                pass

        if no_fallback_rate_limit:
            raise primary_err

        if not has_fallback:
            raise primary_err

        # On rate limit / daily quota: if fallback is also cooling down, fail fast with shortest Retry-After.
        if isinstance(primary_err, LLMRateLimited):
            fb_cd = _get_cooldown_remaining(fallback_model)
            if fb_cd > 0:
                p_cd = _get_cooldown_remaining(primary_model)
                candidates = [c for c in (primary_err.retry_after, p_cd, fb_cd) if c and c > 0]
                shortest = min(candidates) if candidates else fb_cd
                raise LLMRateLimited(
                    f"Both models rate limited ({primary_model}, {fallback_model}); retry after {shortest:.1f}s",
                    retry_after=shortest,
                ) from primary_err

        logger.warning(
            "Primary model=%s failed (%s); attempting one-time fallback model=%s",
            primary_model,
            type(primary_err).__name__,
            fallback_model,
        )
        try:
            content, fb_attempts, usage, eff_fmt = await _call_once_with_retries(
                client=active_client,
                model=fallback_model,
                messages=messages,
                temperature=temperature,
                max_tokens=max_tokens,
                response_format=response_format,
                reasoning_effort=settings.LLM_REASONING_EFFORT,
                max_retries=0,
                schema_name=schema_name,
                allow_wait=allow_wait,
            )
        except LLMRateLimited as fb_err:
            if isinstance(primary_err, LLMRateLimited):
                candidates = [
                    c
                    for c in (
                        primary_err.retry_after,
                        fb_err.retry_after,
                        _get_cooldown_remaining(primary_model),
                        _get_cooldown_remaining(fallback_model),
                    )
                    if c is not None and c > 0
                ]
                shortest = min(candidates) if candidates else fb_err.retry_after
                raise LLMRateLimited(
                    f"Both models rate limited ({primary_model}, {fallback_model}); retry after {shortest}",
                    retry_after=shortest,
                ) from fb_err
            raise
        fb_est_comp = max(max_tokens, 2048) if is_reasoning_model(fallback_model) else max_tokens
        total_attempts += fb_attempts
        # Record fallback & metadata
        record_llm_fallback()
        record_llm_call(usage["total_tokens"])
        record_token_estimate(
            est_prompt_tok, fb_est_comp, usage["prompt_tokens"], usage["completion_tokens"]
        )
        _last_call_meta.set({"model_used": fallback_model, "fallback_used": True})
        latency_ms = int((time.monotonic() - start) * 1000)
        logger.info(
            "LLM fallback completed model=%s latency_ms=%d attempts=%d "
            "est_prompt_tokens=%d actual_prompt_tokens=%d "
            "est_completion_tokens=%d actual_completion_tokens=%d total_tokens=%d",
            fallback_model,
            latency_ms,
            total_attempts,
            est_prompt_tok,
            usage["prompt_tokens"],
            fb_est_comp,
            usage["completion_tokens"],
            usage["total_tokens"],
        )
        return content, fallback_model, total_attempts, usage, eff_fmt

    finally:
        if own_client:
            try:
                await active_client.close()
            except Exception:
                pass


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


async def generate_text(
    prompt: str,
    *,
    system: Optional[str] = None,
    model: Optional[str] = None,
    temperature: float = 0.2,
    max_tokens: int = 1024,
    client: Optional[AsyncOpenAI] = None,
    allow_wait: bool = False,
) -> str:
    """Generate a plain-text completion using the configured OpenAI-compatible LLM."""
    messages: List[Dict[str, str]] = []
    if system:
        messages.append({"role": "system", "content": system})
    messages.append({"role": "user", "content": prompt})

    content, _, _, _, _ = await _run_with_fallback(
        messages=messages,
        temperature=temperature,
        max_tokens=max_tokens,
        response_format=None,
        model=model,
        client=client,
        allow_wait=allow_wait,
    )
    return _strip_reasoning_and_fences(content)


async def generate_json(
    prompt: str,
    schema: Type[T],
    *,
    system: Optional[str] = None,
    model: Optional[str] = None,
    temperature: float = 0.2,
    max_tokens: int = 2048,
    client: Optional[AsyncOpenAI] = None,
    reasoning_effort: Optional[str] = None,
    schema_name: Optional[str] = None,
    allow_wait: bool = False,
) -> T:
    """Generate a structured JSON response validated against a Pydantic schema.

    Uses `LLM_JSON_MODE` (`json_schema` or `json_object`), downgrades from
    `json_schema` to `json_object` automatically if rejected, and performs
    one repair retry if parsing/validation fails before raising `LLMResponseError`.
    """
    settings = get_settings()
    effective_mode = get_effective_json_mode(model)
    if effective_mode == "json_schema":
        response_format: Dict[str, Any] = _build_json_schema_format(schema)
    else:
        response_format = {"type": "json_object"}

    schema_hint = json.dumps(schema.model_json_schema())
    sys_msg = (
        f"{system}\n\n" if system else ""
    ) + f"Respond ONLY with a valid JSON object matching this JSON Schema:\n{schema_hint}"

    messages: List[Dict[str, str]] = [
        {"role": "system", "content": sys_msg},
        {"role": "user", "content": prompt},
    ]

    content, used_model, _, _, eff_fmt = await _run_with_fallback(
        messages=messages,
        temperature=temperature,
        max_tokens=max_tokens,
        response_format=response_format,
        model=model,
        client=client,
        schema_name=schema.__name__,
        reasoning_effort=reasoning_effort,
        allow_wait=allow_wait,
    )

    cleaned = _strip_reasoning_and_fences(content)
    try:
        parsed = json.loads(cleaned)
        return schema.model_validate(parsed)
    except (json.JSONDecodeError, ValidationError) as first_err:
        logger.warning(
            "LLM JSON validation failed on first attempt (model=%s): %s; attempting repair retry",
            used_model,
            first_err,
        )
        repair_messages = messages + [
            {"role": "assistant", "content": cleaned},
            {
                "role": "user",
                "content": (
                    f"Your previous response was invalid JSON or failed schema validation "
                    f"({first_err}). Return ONLY a corrected JSON object matching the schema."
                ),
            },
        ]
        own_client = client is None
        active_client = client or make_async_client()
        try:
            repaired_content, _, repaired_usage, _ = await _call_once_with_retries(
                client=active_client,
                model=used_model,
                messages=repair_messages,
                temperature=temperature,
                max_tokens=max_tokens,
                response_format=eff_fmt,
                reasoning_effort=settings.LLM_REASONING_EFFORT,
                max_retries=0,
                allow_wait=allow_wait,
            )
            record_llm_call(repaired_usage["total_tokens"])
        finally:
            if own_client:
                try:
                    await active_client.close()
                except Exception:
                    pass

        repaired_cleaned = _strip_reasoning_and_fences(repaired_content)
        try:
            repaired_parsed = json.loads(repaired_cleaned)
            return schema.model_validate(repaired_parsed)
        except (json.JSONDecodeError, ValidationError) as second_err:
            raise LLMResponseError(
                f"LLM returned invalid JSON after repair retry: {second_err}"
            ) from second_err


async def preflight_quota(
    needed_calls: int,
    *,
    needed_tokens: Optional[int] = None,
    model: Optional[str] = None,
    client: Optional[AsyncOpenAI] = None,
) -> tuple[bool, Optional[int], str]:
    """Run one minimal LLM call to inspect rate-limit headers before a live batch.

    Returns (ok, remaining_requests_or_none, message). Never prints secrets.
    """
    settings = get_settings()
    target_model = model or settings.LLM_MODEL
    est_tokens = needed_tokens if needed_tokens is not None else needed_calls * 2500
    own_client = client is None
    active_client = client or make_async_client()
    try:
        resp, raw_headers = await _create_completion_with_headers(
            active_client,
            model=target_model,
            messages=[{"role": "user", "content": "Reply ok."}],
            max_completion_tokens=16,
        )
        info = _record_headers_from_obj(target_model, raw_headers or resp)
        rem_req = info.get("remaining_requests")
        rem_tok = info.get("remaining_tokens")
        if rem_req is None and rem_tok is None:
            return (
                True,
                None,
                f"need ~{needed_calls} calls / ~{est_tokens} tokens "
                "(provider did not report remaining; continuing)",
            )
        r_str = str(rem_req) if rem_req is not None else "unknown"
        k_str = str(rem_tok) if rem_tok is not None else "unknown"
        msg = (
            f"need ~{needed_calls} calls / ~{est_tokens} tokens, "
            f"provider reports {r_str} requests / {k_str} tokens remaining"
        )
        if rem_req is not None and rem_req < needed_calls:
            return False, rem_req, msg
        return True, rem_req, msg
    except RateLimitError as exc:
        info = _record_headers_from_obj(target_model, exc)
        rem_req = info.get("remaining_requests", 0)
        rem_tok = info.get("remaining_tokens")
        k_str = str(rem_tok) if rem_tok is not None else "unknown"
        return (
            False,
            rem_req,
            f"need ~{needed_calls} calls / ~{est_tokens} tokens, "
            f"provider reports {rem_req} requests / {k_str} tokens remaining",
        )
    except Exception as exc:  # noqa: BLE001
        return True, None, f"preflight skipped after non-quota error: {type(exc).__name__}"
    finally:
        if own_client:
            try:
                await active_client.close()
            except Exception:
                pass


async def list_models(*, client: Optional[AsyncOpenAI] = None) -> List[str]:
    """List available model IDs from the configured LLM API."""
    own_client = client is None
    active_client = client or make_async_client()
    try:
        resp = await active_client.models.list()
        data = getattr(resp, "data", []) or []
        return sorted(str(getattr(m, "id", "")) for m in data if getattr(m, "id", None))
    except (AuthenticationError, PermissionDeniedError) as exc:
        logger.error(
            "LLM authentication failed while listing models (status=%s) — LLM_API_KEY is invalid or revoked",
            getattr(exc, "status_code", 401),
        )
        raise LLMAuthError(
            "LLM provider rejected the API key. Verify LLM_API_KEY is valid and active."
        ) from exc
    except APITimeoutError as exc:
        raise LLMTimeout(f"Timed out listing models: {exc}") from exc
    except RateLimitError as exc:
        raise LLMRateLimited(f"Rate limited listing models: {exc}") from exc
    except Exception as exc:
        raise LLMResponseError(f"Failed to list models: {exc}") from exc
    finally:
        if own_client:
            try:
                await active_client.close()
            except Exception:
                pass
