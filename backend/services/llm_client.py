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
from datetime import datetime, timedelta, timezone
import json
import logging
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

    def __init__(self, message: str, retry_after: Optional[float] = None):
        super().__init__(message)
        self.retry_after = retry_after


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
        self.cooldown_until: float = 0.0
        self.downgrade_cache: dict[tuple[str, str], bool] = {}
        self._semaphores: dict[int, asyncio.Semaphore] = {}
        self.daily_budget_day: str = ""
        self.daily_budget_used: int = 0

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

    def set_cooldown(self, retry_after: Optional[float]) -> None:
        """Set a cooldown timestamp so concurrent callers wait instead of stampeding."""
        if retry_after is not None:
            self.cooldown_until = time.monotonic() + min(retry_after, 60.0)
        else:
            self.cooldown_until = time.monotonic() + 5.0

    def cooldown_remaining(self) -> float:
        """Return seconds remaining in the cooldown, or 0 if none."""
        return max(0.0, self.cooldown_until - time.monotonic())

    def is_downgraded(self, model: str, schema_name: str) -> bool:
        """Check if (model, schema_name) has been cached as schema-downgraded."""
        return self.downgrade_cache.get((model, schema_name), False)

    def mark_downgraded(self, model: str, schema_name: str) -> None:
        """Cache that (model, schema_name) requires json_object instead of json_schema."""
        self.downgrade_cache[(model, schema_name)] = True

    def reset(self) -> None:
        """Clear all mutable state."""
        self.cooldown_until = 0.0
        self.downgrade_cache.clear()
        self._semaphores.clear()
        self.daily_budget_day = ""
        self.daily_budget_used = 0


# Single shared state instance.
_state = _LLMState()


class LLMMetrics:
    """Resettable LLM client metrics for observability and verify_all reporting.

    Tracks: calls, tokens (prompt/completion/total), 429s, fallbacks,
    downgrades, cache hits.
    """

    def __init__(self) -> None:
        self.calls: int = 0
        self.tokens: int = 0
        self.rate_limited_count: int = 0
        self.fallback_count: int = 0
        self.schema_downgrade_count: int = 0
        self.cache_hits: int = 0

    def reset(self) -> None:
        """Reset all counters to zero."""
        self.calls = 0
        self.tokens = 0
        self.rate_limited_count = 0
        self.fallback_count = 0
        self.schema_downgrade_count = 0
        self.cache_hits = 0

    def snapshot(self) -> Dict[str, int]:
        """Return a copy of all counters as a dict."""
        return {
            "calls": self.calls,
            "tokens": self.tokens,
            "rate_limited_count": self.rate_limited_count,
            "fallback_count": self.fallback_count,
            "schema_downgrade_count": self.schema_downgrade_count,
            "cache_hits": self.cache_hits,
        }


# Single shared metrics instance.
_metrics = LLMMetrics()


def reset_llm_state() -> None:
    """Reset all mutable LLM client state (cooldown, downgrade cache, semaphores, metrics).

    Tests call this between runs so state from one test (e.g. a 429 cooldown or
    a cached schema downgrade) cannot leak into another test or into a verify_all
    subprocess.
    """
    _state.reset()
    _metrics.reset()


def get_llm_metrics() -> LLMMetrics:
    """Return the shared LLM metrics instance (for testing / verify_all reporting)."""
    return _metrics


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


def _set_cooldown(retry_after: Optional[float]) -> None:
    """Set a shared cooldown timestamp so concurrent callers wait instead of stampeding."""
    _state.set_cooldown(retry_after)


def _get_cooldown_remaining() -> float:
    """Return seconds remaining in the shared cooldown, or 0 if none."""
    return _state.cooldown_remaining()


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


def _extract_retry_after(exc: Exception) -> Optional[float]:
    """Extract Retry-After delay in seconds from an OpenAI SDK exception if present."""
    resp = getattr(exc, "response", None)
    if resp is None:
        return None
    headers = getattr(resp, "headers", None)
    if not headers:
        return None
    val = headers.get("retry-after") or headers.get("Retry-After")
    if val is None:
        return None
    try:
        delay = float(val)
        return max(0.0, min(delay, 60.0))
    except (TypeError, ValueError):
        return None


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

        # Check shared cooldown before starting (user-facing calls fail fast if > max_wait)
        cooldown_remaining = _get_cooldown_remaining()
        if cooldown_remaining > 0:
            if not allow_wait and cooldown_remaining > max_wait:
                raise LLMRateLimited(
                    f"LLM shared cooldown {cooldown_remaining:.1f}s exceeds max wait {max_wait}s",
                    retry_after=cooldown_remaining,
                )
            logger.warning(
                "LLM shared cooldown active; waiting %.2fs before call (model=%s)",
                cooldown_remaining,
                model,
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
                resp = await client.chat.completions.create(**kwargs)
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
                retry_after = _extract_retry_after(exc)
                _set_cooldown(retry_after)
                # Respect max wait before checking attempts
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
                    _set_cooldown(_extract_retry_after(exc))
                    raise LLMRateLimited(f"LLM rate limited: {exc}") from exc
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

    try:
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
        # Record metrics
        record_llm_call(usage["total_tokens"])
        logger.info(
            "LLM call completed model=%s latency_ms=%d attempts=%d "
            "prompt_tokens=%d completion_tokens=%d total_tokens=%d",
            primary_model,
            latency_ms,
            total_attempts,
            usage["prompt_tokens"],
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
        # On user-facing calls, fail fast if provider asked for a wait exceeding max_wait.
        if (
            not allow_wait
            and isinstance(primary_err, LLMRateLimited)
            and primary_err.retry_after is not None
            and primary_err.retry_after > settings.LLM_MAX_WAIT_SECONDS
        ):
            raise primary_err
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

        if not fallback_model or fallback_model == primary_model:
            raise primary_err
        logger.warning(
            "Primary model=%s failed (%s); attempting one-time fallback model=%s",
            primary_model,
            type(primary_err).__name__,
            fallback_model,
        )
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
        total_attempts += fb_attempts
        # Record fallback
        record_llm_fallback()
        record_llm_call(usage["total_tokens"])
        latency_ms = int((time.monotonic() - start) * 1000)
        logger.info(
            "LLM fallback completed model=%s latency_ms=%d attempts=%d "
            "prompt_tokens=%d completion_tokens=%d total_tokens=%d",
            fallback_model,
            latency_ms,
            total_attempts,
            usage["prompt_tokens"],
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
