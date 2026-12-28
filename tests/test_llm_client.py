"""Hermetic tests for `backend.services.llm_client` and HTTP error mapping."""

from __future__ import annotations

import asyncio
import json
import time
from types import SimpleNamespace

import httpx
import pytest
from fastapi.testclient import TestClient
from openai import (
    APITimeoutError,
    AuthenticationError,
    BadRequestError,
    PermissionDeniedError,
    RateLimitError,
)
from pydantic import BaseModel

from backend.config import Settings
from backend.services import llm_client


class SampleOut(BaseModel):
    verdict: str
    score: float


def _make_rate_limit_error(retry_after: str | None = None) -> RateLimitError:
    headers = {"retry-after": retry_after} if retry_after is not None else {}
    req = httpx.Request("POST", "https://api.groq.com/openai/v1/chat/completions")
    resp = httpx.Response(429, headers=headers, request=req)
    return RateLimitError("rate limited", response=resp, body=None)


def _make_timeout_error() -> APITimeoutError:
    req = httpx.Request("POST", "https://api.groq.com/openai/v1/chat/completions")
    return APITimeoutError(request=req)


def _make_bad_request_schema_error() -> BadRequestError:
    req = httpx.Request("POST", "https://api.groq.com/openai/v1/chat/completions")
    resp = httpx.Response(400, request=req)
    return BadRequestError(
        "Invalid parameter: response_format json_schema is not supported for this model",
        response=resp,
        body=None,
    )


@pytest.mark.asyncio
async def test_429_retry_after_honored_then_success(monkeypatch, fake_llm_factory):
    """429 with Retry-After sleeps the requested seconds and then succeeds."""
    sleeps: list[float] = []

    async def fake_sleep(delay: float):
        sleeps.append(delay)

    monkeypatch.setattr(llm_client.asyncio, "sleep", fake_sleep)
    monkeypatch.setattr(
        llm_client,
        "get_settings",
        lambda: Settings(LLM_API_KEY="gsk_testkey1234567890", LLM_MAX_RETRIES=2),
    )

    fake = fake_llm_factory(
        [
            _make_rate_limit_error("1.5"),
            json.dumps({"verdict": "True", "score": 0.9}),
        ]
    )
    res = await llm_client.generate_json("check", SampleOut, client=fake)
    assert res.verdict == "True"
    assert sleeps == [1.5]
    assert len(fake.calls) == 2


@pytest.mark.asyncio
async def test_3x_timeout_raises_llm_timeout_and_504_in_router(monkeypatch, fake_llm_factory):
    """Repeated timeouts raise LLMTimeout and map to HTTP 504 on routes."""

    async def no_sleep(_):
        return None

    monkeypatch.setattr(llm_client.asyncio, "sleep", no_sleep)
    monkeypatch.setattr(
        llm_client,
        "get_settings",
        lambda: Settings(
            LLM_API_KEY="gsk_testkey1234567890",
            LLM_MODEL="openai/gpt-oss-120b",
            LLM_FALLBACK_MODEL="openai/gpt-oss-20b",
            LLM_MAX_RETRIES=2,
        ),
    )

    fake = fake_llm_factory(
        [
            _make_timeout_error(),
            _make_timeout_error(),
            _make_timeout_error(),
            _make_timeout_error(),  # fallback attempt also times out
        ]
    )
    with pytest.raises(llm_client.LLMTimeout):
        await llm_client.generate_text("hello", client=fake)
    assert len(fake.calls) == 4  # 3 primary + 1 fallback

    # Verify HTTP 504 mapping through FastAPI router
    from main import app
    from backend.routers import agents as agents_router
    from backend.config import get_settings

    monkeypatch.setattr(
        agents_router,
        "get_settings",
        lambda: Settings(LLM_API_KEY="gsk_testkey1234567890"),
    )
    get_settings.cache_clear()

    async def raise_timeout(_):
        raise llm_client.LLMTimeout("timed out")

    monkeypatch.setattr(agents_router, "generate_defense_async", raise_timeout)
    client = TestClient(app)
    resp = client.post("/api/defense/generate", json={"rumor_text": "test"})
    assert resp.status_code == 504
    assert resp.json()["detail"]["code"] == "llm_timeout"


@pytest.mark.asyncio
async def test_invalid_json_repair_then_success(monkeypatch, fake_llm_factory):
    """Invalid JSON triggers one repair retry and succeeds."""
    monkeypatch.setattr(
        llm_client,
        "get_settings",
        lambda: Settings(LLM_API_KEY="gsk_testkey1234567890"),
    )
    fake = fake_llm_factory(
        [
            "not valid json {{{",
            json.dumps({"verdict": "False", "score": 0.8}),
        ]
    )
    res = await llm_client.generate_json("check", SampleOut, client=fake)
    assert res.verdict == "False"
    assert res.score == 0.8
    assert len(fake.calls) == 2


@pytest.mark.asyncio
async def test_invalid_json_twice_raises_response_error_and_502_in_router(
    monkeypatch, fake_llm_factory
):
    """Two invalid JSON outputs raise LLMResponseError and map to HTTP 502."""
    monkeypatch.setattr(
        llm_client,
        "get_settings",
        lambda: Settings(LLM_API_KEY="gsk_testkey1234567890"),
    )
    fake = fake_llm_factory(["bad json 1", "still bad json"])
    with pytest.raises(llm_client.LLMResponseError):
        await llm_client.generate_json("check", SampleOut, client=fake)
    assert len(fake.calls) == 2

    from main import app
    from backend.routers import agents as agents_router
    from backend.config import get_settings

    monkeypatch.setattr(
        agents_router,
        "get_settings",
        lambda: Settings(LLM_API_KEY="gsk_testkey1234567890"),
    )
    get_settings.cache_clear()

    async def raise_bad_resp(_):
        raise llm_client.LLMResponseError("bad json")

    monkeypatch.setattr(agents_router, "generate_defense_async", raise_bad_resp)
    client = TestClient(app)
    resp = client.post("/api/defense/generate", json={"rumor_text": "test"})
    assert resp.status_code == 502
    assert resp.json()["detail"]["code"] == "llm_response_error"


@pytest.mark.asyncio
async def test_llm_schema_rejected_maps_to_502_in_router(monkeypatch):
    """0C.5: LLMSchemaRejected escaping retry logic maps to HTTP 502
    with code llm_response_error (internal signal, never a client 400)."""
    from main import app
    from backend.routers import agents as agents_router
    from backend.config import get_settings

    monkeypatch.setattr(
        agents_router,
        "get_settings",
        lambda: Settings(LLM_API_KEY="gsk_testkey1234567890"),
    )
    get_settings.cache_clear()

    async def raise_schema_rejected(_):
        raise llm_client.LLMSchemaRejected("json_schema not supported")

    monkeypatch.setattr(agents_router, "generate_defense_async", raise_schema_rejected)
    client = TestClient(app)
    resp = client.post("/api/defense/generate", json={"rumor_text": "test"})
    assert resp.status_code == 502
    assert resp.json()["detail"]["code"] == "llm_response_error"


@pytest.mark.asyncio
async def test_llm_validation_failed_maps_to_502_in_router(monkeypatch):
    """0C.5: LLMValidationFailed escaping retry logic maps to HTTP 502
    with code llm_response_error (internal signal, never a client 400)."""
    from main import app
    from backend.routers import agents as agents_router
    from backend.config import get_settings

    monkeypatch.setattr(
        agents_router,
        "get_settings",
        lambda: Settings(LLM_API_KEY="gsk_testkey1234567890"),
    )
    get_settings.cache_clear()

    async def raise_validation_failed(_):
        raise llm_client.LLMValidationFailed("json_validate_failed")

    monkeypatch.setattr(agents_router, "generate_defense_async", raise_validation_failed)
    client = TestClient(app)
    resp = client.post("/api/defense/generate", json={"rumor_text": "test"})
    assert resp.status_code == 502
    assert resp.json()["detail"]["code"] == "llm_response_error"


@pytest.mark.asyncio
async def test_json_schema_rejected_downgrades_to_json_object(monkeypatch, fake_llm_factory):
    """When provider rejects json_schema, automatically downgrade to json_object."""
    monkeypatch.setattr(
        llm_client,
        "get_settings",
        lambda: Settings(
            LLM_API_KEY="gsk_testkey1234567890",
            LLM_MODEL="openai/gpt-oss-20b",
            LLM_JSON_MODE="json_schema",
            LLM_MAX_RETRIES=0,
        ),
    )
    fake = fake_llm_factory(
        [
            _make_bad_request_schema_error(),
            json.dumps({"verdict": "True", "score": 0.95}),
        ]
    )
    res = await llm_client.generate_json("check", SampleOut, client=fake)
    assert res.verdict == "True"
    assert fake.calls[0]["response_format"]["type"] == "json_schema"
    assert fake.calls[1]["response_format"]["type"] == "json_object"


@pytest.mark.asyncio
async def test_fallback_model_used_after_retries(monkeypatch, fake_llm_factory):
    """After primary model exhausts retries, one-time fallback uses LLM_FALLBACK_MODEL."""

    async def no_sleep(_):
        return None

    monkeypatch.setattr(llm_client.asyncio, "sleep", no_sleep)
    monkeypatch.setattr(
        llm_client,
        "get_settings",
        lambda: Settings(
            LLM_API_KEY="gsk_testkey1234567890",
            LLM_MODEL="openai/gpt-oss-120b",
            LLM_FALLBACK_MODEL="openai/gpt-oss-20b",
            LLM_MAX_RETRIES=1,
        ),
    )

    fake = fake_llm_factory(
        [
            _make_rate_limit_error("0"),
            _make_rate_limit_error("0"),
            "<think>internal reasoning</think>Final concise answer",
        ]
    )
    text = await llm_client.generate_text("hello", client=fake)
    assert text == "Final concise answer"
    assert [c["model"] for c in fake.calls] == [
        "openai/gpt-oss-120b",
        "openai/gpt-oss-120b",
        "openai/gpt-oss-20b",
    ]
    # Reasoning model handling: no temperature, generous max_completion_tokens
    assert "temperature" not in fake.calls[0]
    assert fake.calls[0]["max_completion_tokens"] >= 2048


@pytest.mark.asyncio
@pytest.mark.parametrize("status_code", [401, 403])
async def test_401_403_raises_llm_auth_error_logs_operator_and_503_in_router(
    monkeypatch, caplog, fake_llm_factory, status_code
):
    """401/403 maps to LLMAuthError -> HTTP 503 llm_auth_failed and logs safely without key."""
    secret_key = "gsk_supersecretkeyvalue1234567890"
    monkeypatch.setattr(
        llm_client,
        "get_settings",
        lambda: Settings(_env_file=None, LLM_API_KEY=secret_key),
    )

    req = httpx.Request("POST", "https://api.groq.com/openai/v1/chat/completions")
    resp = httpx.Response(status_code, request=req)
    exc = (
        AuthenticationError("Invalid API key", response=resp, body=None)
        if status_code == 401
        else PermissionDeniedError("Revoked key", response=resp, body=None)
    )
    fake = fake_llm_factory([exc])

    with caplog.at_level("ERROR"):
        with pytest.raises(llm_client.LLMAuthError) as exc_info:
            await llm_client.generate_text("hello", client=fake)

    assert exc_info.value.status_code == 503
    assert exc_info.value.error_code == "llm_auth_failed"
    # Must fail fast without retrying or falling back
    assert len(fake.calls) == 1
    log_text = "\n".join(r.getMessage() for r in caplog.records)
    assert "LLM_API_KEY is invalid or revoked" in log_text
    assert secret_key not in log_text

    # Router mapping -> 503 {"detail": {"code": "llm_auth_failed", ...}}
    from main import app
    from backend.routers import agents as agents_router
    from backend.config import get_settings

    monkeypatch.setattr(
        agents_router,
        "get_settings",
        lambda: Settings(_env_file=None, LLM_API_KEY=secret_key),
    )
    get_settings.cache_clear()

    async def raise_auth(_):
        raise llm_client.LLMAuthError("LLM provider rejected the API key.")

    monkeypatch.setattr(agents_router, "generate_defense_async", raise_auth)
    client = TestClient(app)
    http_resp = client.post("/api/defense/generate", json={"rumor_text": "test"})
    assert http_resp.status_code == 503
    assert http_resp.json()["detail"]["code"] == "llm_auth_failed"


# ---------------------------------------------------------------------------
# B5: LLM client robustness tests (concurrency, cooldown, downgrade cache,
# validation failure, unrelated 400)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_b5_concurrency_respects_semaphore(monkeypatch, fake_llm_factory):
    """B5: Concurrent calls never exceed LLM_MAX_CONCURRENCY (default 2)."""
    max_concurrent = 0
    current_concurrent = 0
    sleeps: list[float] = []

    async def fake_sleep(delay: float):
        sleeps.append(delay)

    monkeypatch.setattr(llm_client.asyncio, "sleep", fake_sleep)
    monkeypatch.setattr(
        llm_client,
        "get_settings",
        lambda: Settings(
            LLM_API_KEY="gsk_testkey1234567890",
            LLM_MAX_CONCURRENCY=2,
            LLM_MAX_RETRIES=0,
        ),
    )
    llm_client.reset_llm_state()

    # Slow fake: each call holds the semaphore briefly
    async def slow_create(**kwargs):
        nonlocal max_concurrent, current_concurrent
        current_concurrent += 1
        max_concurrent = max(max_concurrent, current_concurrent)
        await asyncio.sleep(0.05)
        current_concurrent -= 1
        return SimpleNamespace(
            choices=[
                SimpleNamespace(
                    message=SimpleNamespace(content=json.dumps({"verdict": "True", "score": 0.9}))
                )
            ],
            usage=None,
        )

    fake = fake_llm_factory([])
    fake.chat.completions.create = slow_create

    # Launch 5 concurrent calls
    results = await asyncio.gather(
        *[llm_client.generate_json("check", SampleOut, client=fake) for _ in range(5)]
    )
    assert max_concurrent <= 2, f"Concurrency exceeded semaphore: max={max_concurrent}"
    assert all(r.verdict == "True" for r in results)


@pytest.mark.asyncio
async def test_b5_429_sets_cooldown_concurrent_call_waits(monkeypatch, fake_llm_factory):
    """B5: A 429 sets shared cooldown; a concurrent call waits instead of stampeding."""
    sleeps: list[float] = []

    async def fake_sleep(delay: float):
        sleeps.append(delay)

    monkeypatch.setattr(llm_client.asyncio, "sleep", fake_sleep)
    monkeypatch.setattr(
        llm_client,
        "get_settings",
        lambda: Settings(
            LLM_API_KEY="gsk_testkey1234567890",
            LLM_MODEL="openai/gpt-oss-120b",
            LLM_FALLBACK_MODEL="openai/gpt-oss-120b",
            LLM_MAX_RETRIES=0,
            LLM_MAX_WAIT_SECONDS=30,
        ),
    )
    llm_client.reset_llm_state()

    call_times: list[float] = []
    call_count = 0

    async def create_with_429(**kwargs):
        nonlocal call_count
        call_count += 1
        call_times.append(time.monotonic())
        if call_count == 1:
            # First call: 429 with Retry-After
            req = httpx.Request("POST", "https://api.groq.com/v1/chat/completions")
            resp = httpx.Response(429, headers={"retry-after": "2.0"}, request=req)
            raise RateLimitError("rate limited", response=resp, body=None)
        # Second call: success
        return SimpleNamespace(
            choices=[
                SimpleNamespace(
                    message=SimpleNamespace(content=json.dumps({"verdict": "True", "score": 0.9}))
                )
            ],
            usage=None,
        )

    fake = fake_llm_factory([])
    fake.chat.completions.create = create_with_429

    # Call 1 gets 429, sets cooldown
    with pytest.raises(llm_client.LLMRateLimited):
        await llm_client.generate_json("check", SampleOut, client=fake)

    assert llm_client._get_cooldown_remaining() > 0, "Cooldown should be set after 429"

    # Call 2 should wait for cooldown before attempting
    try:
        await llm_client.generate_json("check", SampleOut, client=fake)
    except llm_client.LLMRateLimited:
        pass  # may still fail if cooldown not enough
    # The second call should have waited for cooldown (at least some sleep)
    assert any(s >= 1.0 for s in sleeps), f"Expected a cooldown sleep >=1s, got {sleeps}"


@pytest.mark.asyncio
async def test_b5_exceeding_max_wait_raises_429_with_retry_after(monkeypatch, fake_llm_factory):
    """B5: Exceeding LLM_MAX_WAIT_SECONDS raises LLMRateLimited with Retry-After."""
    sleeps: list[float] = []

    async def fake_sleep(delay: float):
        sleeps.append(delay)

    monkeypatch.setattr(llm_client.asyncio, "sleep", fake_sleep)
    monkeypatch.setattr(llm_client.time, "monotonic", lambda: 1000.0)
    monkeypatch.setattr(
        llm_client,
        "get_settings",
        lambda: Settings(
            LLM_API_KEY="gsk_testkey1234567890",
            LLM_MAX_RETRIES=2,
            LLM_MAX_WAIT_SECONDS=0.1,  # very small max wait
        ),
    )
    llm_client.reset_llm_state()

    req = httpx.Request("POST", "https://api.groq.com/v1/chat/completions")
    resp = httpx.Response(429, headers={"retry-after": "30.0"}, request=req)
    rate_limit_error = RateLimitError("rate limited", response=resp, body=None)

    fake = fake_llm_factory([rate_limit_error, rate_limit_error, rate_limit_error])

    with pytest.raises(llm_client.LLMRateLimited) as exc_info:
        await llm_client.generate_json("check", SampleOut, client=fake)
    assert exc_info.value.retry_after == 30.0


@pytest.mark.asyncio
async def test_b5_downgrade_cached_one_400_across_3_calls(monkeypatch, fake_llm_factory):
    """B5: Schema downgrade is cached per (model, schema_name); exactly one 400
    across 3 calls with the same model+schema."""
    monkeypatch.setattr(
        llm_client,
        "get_settings",
        lambda: Settings(
            LLM_API_KEY="gsk_testkey1234567890",
            LLM_MODEL="openai/gpt-oss-20b",
            LLM_JSON_MODE="json_schema",
            LLM_MAX_RETRIES=0,
        ),
    )
    llm_client.reset_llm_state()

    schema_error_count = 0

    async def count_schema_errors(**kwargs):
        nonlocal schema_error_count
        rf = kwargs.get("response_format", {})
        if rf.get("type") == "json_schema":
            schema_error_count += 1
            req = httpx.Request("POST", "https://api.groq.com/v1/chat/completions")
            resp = httpx.Response(
                400,
                request=req,
                headers={"content-type": "application/json"},
            )
            raise BadRequestError(
                "json_schema not supported",
                response=resp,
                body=b'{"error":"json_schema not supported"}',
            )
        return SimpleNamespace(
            choices=[
                SimpleNamespace(
                    message=SimpleNamespace(content=json.dumps({"verdict": "True", "score": 0.9}))
                )
            ],
            usage=None,
        )

    fake = fake_llm_factory([])
    fake.chat.completions.create = count_schema_errors

    # 3 calls with same model + schema -> only 1 should get json_schema (and 400)
    for _ in range(3):
        await llm_client.generate_json("check", SampleOut, client=fake)

    assert schema_error_count == 1, f"Expected exactly 1 schema 400, got {schema_error_count}"


@pytest.mark.asyncio
async def test_b5_json_validate_failed_repair_on_same_model_then_fallback(
    monkeypatch, fake_llm_factory
):
    """B5: json_validate_failed -> ONE repair retry on same model, then fallback."""

    async def no_sleep(_):
        return None

    monkeypatch.setattr(llm_client.asyncio, "sleep", no_sleep)
    monkeypatch.setattr(
        llm_client,
        "get_settings",
        lambda: Settings(
            LLM_API_KEY="gsk_testkey1234567890",
            LLM_MODEL="openai/gpt-oss-120b",
            LLM_FALLBACK_MODEL="openai/gpt-oss-20b",
            LLM_MAX_RETRIES=0,
        ),
    )
    llm_client.reset_llm_state()

    call_models: list[str] = []

    async def track_models(**kwargs):
        call_models.append(kwargs.get("model", "unknown"))
        # First two calls: validation failed (400 with json_validate_failed)
        if len(call_models) <= 2:
            req = httpx.Request("POST", "https://api.groq.com/v1/chat/completions")
            resp = httpx.Response(
                400,
                request=req,
                headers={"content-type": "application/json"},
            )
            raise BadRequestError(
                "json_validate_failed: failed_generation",
                response=resp,
                body=b'{"error":"json_validate_failed","failed_generation":"..."}',
            )
        # Third call: success
        return SimpleNamespace(
            choices=[
                SimpleNamespace(
                    message=SimpleNamespace(content=json.dumps({"verdict": "False", "score": 0.5}))
                )
            ],
            usage=None,
        )

    fake = fake_llm_factory([])
    fake.chat.completions.create = track_models

    res = await llm_client.generate_json("check", SampleOut, client=fake)
    assert res.verdict == "False"
    # Primary model (2 validation failures) + fallback model (1 success)
    assert call_models == [
        "openai/gpt-oss-120b",
        "openai/gpt-oss-120b",
        "openai/gpt-oss-20b",
    ]


@pytest.mark.asyncio
async def test_b5_unrelated_400_no_fallback(monkeypatch, fake_llm_factory):
    """B5: Unrelated 400 (not schema rejection, not validation failure) ->
    typed LLMResponseError, no fallback."""
    monkeypatch.setattr(
        llm_client,
        "get_settings",
        lambda: Settings(
            LLM_API_KEY="gsk_testkey1234567890",
            LLM_MODEL="openai/gpt-oss-120b",
            LLM_FALLBACK_MODEL="openai/gpt-oss-20b",
            LLM_MAX_RETRIES=0,
        ),
    )
    llm_client.reset_llm_state()

    call_models: list[str] = []

    async def track_models(**kwargs):
        call_models.append(kwargs.get("model", "unknown"))
        req = httpx.Request("POST", "https://api.groq.com/v1/chat/completions")
        resp = httpx.Response(
            400,
            request=req,
            headers={"content-type": "application/json"},
        )
        raise BadRequestError(
            "some other bad request",
            response=resp,
            body=b'{"error":"some other bad request"}',
        )

    fake = fake_llm_factory([])
    fake.chat.completions.create = track_models

    with pytest.raises(llm_client.LLMResponseError):
        await llm_client.generate_json("check", SampleOut, client=fake)
    # No fallback - only primary model called
    assert call_models == ["openai/gpt-oss-120b"]


@pytest.mark.asyncio
async def test_b5_to_strict_json_schema_on_verdict_model(monkeypatch):
    """B3: to_strict_json_schema produces provider-compatible schema for Verdict."""
    from backend.services.claim_pipeline import JudgeVerdictSchema

    strict = llm_client.to_strict_json_schema(JudgeVerdictSchema)
    # to_strict_json_schema returns the raw schema dict (no json_schema wrapper)
    assert strict.get("additionalProperties") is False
    required = set(strict.get("required", []))
    assert "verdict" in required
    assert "confidence" in required
    assert "explanation" in required
    # No unsupported keywords
    schema_str = json.dumps(strict)
    assert "minimum" not in schema_str
    assert "maximum" not in schema_str
    assert "pattern" not in schema_str
    # Literal enum preserved
    verdict_prop = strict["properties"]["verdict"]
    assert "enum" in verdict_prop or verdict_prop.get("type") == "string"


@pytest.mark.asyncio
async def test_b5_per_loop_semaphore_two_event_loops(monkeypatch, fake_llm_factory):
    """B4: The semaphore is created lazily per running event loop; using the
    client in two different loops in sequence does not error."""
    import threading

    monkeypatch.setattr(
        llm_client,
        "get_settings",
        lambda: Settings(
            LLM_API_KEY="gsk_testkey1234567890",
            LLM_MAX_CONCURRENCY=2,
            LLM_MAX_RETRIES=0,
        ),
    )
    llm_client.reset_llm_state()

    async def success_create(**kwargs):
        return SimpleNamespace(
            choices=[
                SimpleNamespace(
                    message=SimpleNamespace(content=json.dumps({"verdict": "True", "score": 0.9}))
                )
            ],
            usage=None,
        )

    fake = fake_llm_factory([])
    fake.chat.completions.create = success_create

    results: list[str] = []
    errors: list[str] = []

    async def run_in_loop():
        try:
            res = await llm_client.generate_json("check", SampleOut, client=fake)
            results.append(res.verdict)
        except Exception as e:  # noqa: BLE001
            errors.append(str(e))

    # Loop 1: the pytest asyncio loop.
    await run_in_loop()

    # Loop 2: run in a separate thread with its own brand-new event loop.
    def thread_runner() -> None:
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        try:
            loop.run_until_complete(run_in_loop())
        finally:
            loop.close()
            asyncio.set_event_loop(None)

    thread = threading.Thread(target=thread_runner)
    thread.start()
    thread.join()

    assert not errors, f"Errors across loops: {errors}"
    assert results == ["True", "True"]
    llm_client.reset_llm_state()


# ---------------------------------------------------------------------------
# E2: strict json schema helper + capability table tests
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_get_effective_json_mode_returns_json_object_for_capability_model(
    monkeypatch,
):
    """E2b: get_effective_json_mode returns "json_object" for models mapped in
    llm_capabilities.json (e.g. openai/gpt-oss-120b), even when
    LLM_JSON_MODE=json_schema is configured."""
    monkeypatch.setattr(
        llm_client,
        "get_settings",
        lambda: Settings(
            LLM_API_KEY="gsk_testkey1234567890",
            LLM_MODEL="openai/gpt-oss-120b",
            LLM_JSON_MODE="json_schema",
        ),
    )
    llm_client.reset_llm_state()
    assert llm_client.get_effective_json_mode("openai/gpt-oss-120b") == "json_object"
    # Unknown models fall back to LLM_JSON_MODE
    assert llm_client.get_effective_json_mode("openai/gpt-oss-20b") == "json_schema"
    llm_client.reset_llm_state()


@pytest.mark.asyncio
async def test_to_strict_json_schema_recursive():
    """E2: to_strict_json_schema produces a fully strict schema: every object
    node (top level, $defs, properties, items, anyOf/oneOf/allOf) has
    additionalProperties:false and required == list(properties)."""
    from backend.services.claim_pipeline import JudgeVerdictSchema

    strict = llm_client.to_strict_json_schema(JudgeVerdictSchema)
    schema = strict

    def check_obj(node: dict, path: str = "root"):
        assert node.get("type") == "object", f"{path}: type is not object"
        assert node.get("additionalProperties") is False, (
            f"{path}: additionalProperties is not false"
        )
        props = node.get("properties", {})
        required = node.get("required", [])
        assert set(required) == set(props.keys()), (
            f"{path}: required={sorted(required)} != properties={sorted(props.keys())}"
        )
        for prop_name, prop_node in props.items():
            if prop_node.get("type") == "object" or "properties" in prop_node:
                check_obj(prop_node, f"{path}.{prop_name}")

    check_obj(schema)


@pytest.mark.asyncio
async def test_capability_table_prevents_json_schema_request(monkeypatch, fake_llm_factory):
    """E2b: with llm_capabilities.json mapping gpt-oss-120b to json_object,
    generate_json sends NO json_schema request at all (no wasted 400)."""
    json_schema_requests = 0

    async def count_schema_requests(**kwargs):
        nonlocal json_schema_requests
        rf = kwargs.get("response_format", {})
        if rf.get("type") == "json_schema":
            json_schema_requests += 1
        return SimpleNamespace(
            choices=[
                SimpleNamespace(
                    message=SimpleNamespace(content=json.dumps({"verdict": "True", "score": 0.9}))
                )
            ],
            usage=None,
        )

    monkeypatch.setattr(
        llm_client,
        "get_settings",
        lambda: Settings(
            LLM_API_KEY="gsk_testkey1234567890",
            LLM_MODEL="openai/gpt-oss-120b",
            LLM_JSON_MODE="json_schema",
            LLM_MAX_RETRIES=0,
        ),
    )
    llm_client.reset_llm_state()

    fake = fake_llm_factory([])
    fake.chat.completions.create = count_schema_requests

    await llm_client.generate_json("check", SampleOut, client=fake)
    assert json_schema_requests == 0, (
        f"Expected 0 json_schema requests (capability table maps to json_object), "
        f"got {json_schema_requests}"
    )
    llm_client.reset_llm_state()


def test_build_json_schema_format_uses_strict_sanitizer():
    """_build_json_schema_format must strip unsupported keywords (no duplicate overwrite)."""
    from backend.services.claim_pipeline import JudgeVerdictSchema

    fmt = llm_client._build_json_schema_format(JudgeVerdictSchema)
    assert fmt["type"] == "json_schema"
    schema = fmt["json_schema"]["schema"]
    assert schema["additionalProperties"] is False
    schema_str = json.dumps(schema)
    for forbidden in ('"minimum"', '"maximum"', '"default"', '"title"'):
        assert forbidden not in schema_str, f"Unexpected keyword {forbidden} in strict schema"


@pytest.mark.asyncio
async def test_llm_metrics_counts_retried_429_and_repair_call(monkeypatch, fake_llm_factory):
    """Metrics must count retried 429s and JSON repair retry calls/tokens."""
    from openai import RateLimitError
    import httpx

    monkeypatch.setattr(
        llm_client,
        "get_settings",
        lambda: Settings(
            LLM_API_KEY="gsk_testkey1234567890",
            LLM_MODEL="openai/gpt-oss-120b",
            LLM_FALLBACK_MODEL="openai/gpt-oss-20b",
            LLM_MAX_RETRIES=1,
            LLM_MAX_WAIT_SECONDS=5.0,
        ),
    )

    async def _noop_sleep(_s=0):
        return None

    monkeypatch.setattr(asyncio, "sleep", _noop_sleep)
    llm_client.reset_llm_state()

    req = httpx.Request("POST", "https://api.groq.com/openai/v1/chat/completions")
    resp_429 = httpx.Response(429, headers={"retry-after": "0"}, request=req)
    responses = [
        RateLimitError("rate limited", response=resp_429, body=None),
        SimpleNamespace(
            choices=[SimpleNamespace(message=SimpleNamespace(content="not valid json"))],
            usage=SimpleNamespace(prompt_tokens=10, completion_tokens=5, total_tokens=15),
        ),
        SimpleNamespace(
            choices=[
                SimpleNamespace(
                    message=SimpleNamespace(content=json.dumps({"verdict": "True", "score": 0.9}))
                )
            ],
            usage=SimpleNamespace(prompt_tokens=20, completion_tokens=10, total_tokens=30),
        ),
    ]

    async def scripted_create(**kwargs):
        item = responses.pop(0)
        if isinstance(item, Exception):
            raise item
        return item

    fake = fake_llm_factory([])
    fake.chat.completions.create = scripted_create

    result = await llm_client.generate_json("check", SampleOut, client=fake)
    assert result.verdict == "True"
    snap = llm_client.get_llm_metrics().snapshot()
    assert snap["rate_limited_count"] == 1
    assert snap["calls"] == 2
    assert snap["tokens"] == 45
    llm_client.reset_llm_state()


@pytest.mark.asyncio
async def test_llm_daily_call_budget_exhausted_and_readyz(monkeypatch, fake_llm_factory):
    """LLM_DAILY_CALL_BUDGET stops outbound calls with 503 llm_budget_exhausted and Retry-After."""
    from fastapi.testclient import TestClient

    from backend.routers import health as health_mod
    from main import app as root_app

    s = Settings(
        _env_file=None,
        LLM_API_KEY="gsk_testkey1234567890",
        LLM_MODEL="openai/gpt-oss-120b",
        LLM_FALLBACK_MODEL="openai/gpt-oss-20b",
        LLM_DAILY_CALL_BUDGET=1,
    )
    monkeypatch.setattr(llm_client, "get_settings", lambda: s)
    monkeypatch.setattr(health_mod, "get_settings", lambda: s)
    llm_client.reset_llm_state()

    fake = fake_llm_factory(["ok"])
    out = await llm_client.generate_text("first", client=fake)
    assert out == "ok"

    client = TestClient(root_app)
    r = client.get("/api/readyz")
    assert r.status_code == 200
    budget = r.json()["dependencies"]["llm_daily_budget"]
    assert budget["used"] == 1
    assert budget["limit"] == 1

    with pytest.raises(llm_client.LLMBudgetExhausted) as exc_info:
        await llm_client.generate_text("second", client=fake)
    assert exc_info.value.status_code == 503
    assert exc_info.value.error_code == "llm_budget_exhausted"
    assert exc_info.value.retry_after is not None and exc_info.value.retry_after >= 1

    llm_client.reset_llm_state()


@pytest.mark.asyncio
async def test_llm_long_retry_after_fails_fast_unless_allow_wait(monkeypatch, fake_llm_factory):
    """User-facing calls fail fast on long Retry-After; allow_wait=True waits."""
    import httpx
    from openai import RateLimitError

    s = Settings(
        _env_file=None,
        LLM_API_KEY="gsk_testkey1234567890",
        LLM_MODEL="openai/gpt-oss-120b",
        LLM_FALLBACK_MODEL="openai/gpt-oss-20b",
        LLM_MAX_RETRIES=1,
        LLM_MAX_WAIT_SECONDS=5.0,
    )
    monkeypatch.setattr(llm_client, "get_settings", lambda: s)
    llm_client.reset_llm_state()

    sleeps: list[float] = []

    async def _fake_sleep(seconds: float):
        sleeps.append(seconds)

    monkeypatch.setattr(asyncio, "sleep", _fake_sleep)
    monkeypatch.setattr(llm_client.time, "monotonic", lambda: 1000.0)

    req = httpx.Request("POST", "https://api.groq.com/openai/v1/chat/completions")
    resp_429 = httpx.Response(429, headers={"retry-after": "60"}, request=req)

    calls = 0

    async def _always_429(**kwargs):
        nonlocal calls
        calls += 1
        raise RateLimitError("daily limit", response=resp_429, body=None)

    fake = fake_llm_factory([])
    fake.chat.completions.create = _always_429

    # User-facing (default allow_wait=False): tries fallback once, then fails fast without sleeping
    with pytest.raises(llm_client.LLMRateLimited) as exc_info:
        await llm_client.generate_text("hi", client=fake)
    assert exc_info.value.status_code == 429
    assert exc_info.value.retry_after == 60.0
    assert sleeps == []
    assert calls == 2

    # allow_wait=True: sleeps instead of failing fast
    llm_client.reset_llm_state()
    seq = [
        RateLimitError("daily limit", response=resp_429, body=None),
        SimpleNamespace(
            choices=[SimpleNamespace(message=SimpleNamespace(content="recovered"))],
            usage=SimpleNamespace(prompt_tokens=1, completion_tokens=1, total_tokens=2),
        ),
    ]

    async def _recover(**kwargs):
        item = seq.pop(0)
        if isinstance(item, Exception):
            raise item
        return item

    fake.chat.completions.create = _recover
    out = await llm_client.generate_text("hi", client=fake, allow_wait=True)
    assert out == "recovered"
    assert sleeps == [60.0]
    llm_client.reset_llm_state()
