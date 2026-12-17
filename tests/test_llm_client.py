"""Hermetic tests for `backend.services.llm_client` and HTTP error mapping."""

from __future__ import annotations

import json
from types import SimpleNamespace

import httpx
import pytest
from fastapi.testclient import TestClient
from openai import APITimeoutError, AuthenticationError, BadRequestError, PermissionDeniedError, RateLimitError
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
async def test_json_schema_rejected_downgrades_to_json_object(monkeypatch, fake_llm_factory):
    """When provider rejects json_schema, automatically downgrade to json_object."""
    monkeypatch.setattr(
        llm_client,
        "get_settings",
        lambda: Settings(LLM_API_KEY="gsk_testkey1234567890", LLM_JSON_MODE="json_schema"),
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
