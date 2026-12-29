"""Hermetic tests for TPM-aware pacing, quick user fallback, header overrides, and token estimates."""

from __future__ import annotations

from types import SimpleNamespace

import httpx
import pytest
from openai import RateLimitError

from backend.config import Settings
from backend.services import llm_client


class _FakeRawResp:
    def __init__(self, headers: dict[str, str], parsed):
        self.headers = httpx.Headers(headers)
        self._parsed = parsed

    def parse(self):
        return self._parsed


class _TrackingClient:
    def __init__(self, handler):
        self.models_called: list[str] = []
        self._handler = handler
        self.chat = SimpleNamespace(
            completions=SimpleNamespace(
                with_raw_response=SimpleNamespace(create=self._create),
            )
        )

    async def _create(self, **kwargs):
        model = kwargs["model"]
        self.models_called.append(model)
        result = self._handler(kwargs)
        if isinstance(result, Exception):
            raise result
        content, total, headers = result
        parsed = SimpleNamespace(
            choices=[SimpleNamespace(message=SimpleNamespace(content=content))],
            usage=SimpleNamespace(
                prompt_tokens=total // 2,
                completion_tokens=total - total // 2,
                total_tokens=total,
            ),
        )
        return _FakeRawResp(headers, parsed)

    async def close(self):
        return None


@pytest.mark.asyncio
async def test_tpm_pacing_waits_when_within_user_limit(monkeypatch):
    clock = {"now": 1000.0}
    sleeps: list[float] = []

    async def fake_sleep(delay: float):
        sleeps.append(delay)
        clock["now"] += delay

    monkeypatch.setattr(llm_client.time, "monotonic", lambda: clock["now"])
    monkeypatch.setattr(llm_client.asyncio, "sleep", fake_sleep)
    s = Settings(
        _env_file=None,
        LLM_API_KEY="gsk_fake_test_key_1234567890",
        LLM_MODEL="openai/gpt-oss-120b",
        LLM_FALLBACK_MODEL="openai/gpt-oss-20b",
        LLM_TPM_LIMIT=8000,
        LLM_USER_MAX_WAIT_SECONDS=8.0,
    )
    monkeypatch.setattr(llm_client, "get_settings", lambda: s)
    llm_client.reset_llm_state()

    # Record 7000 tokens used 55s ago -> frees up in 5.0s (<= 8.0s user limit).
    llm_client._state.record_tpm_usage("openai/gpt-oss-120b", 7000, now=945.0)
    client = _TrackingClient(lambda kw: ("ok", 100, {}))
    out = await llm_client.generate_text("hello", max_tokens=500, client=client)
    assert out == "ok"
    assert client.models_called == ["openai/gpt-oss-120b"]
    assert sleeps == [pytest.approx(5.0)]


@pytest.mark.asyncio
async def test_tpm_pacing_switches_to_fallback_when_wait_exceeds_user_limit(monkeypatch):
    clock = {"now": 1000.0}
    sleeps: list[float] = []

    async def fake_sleep(delay: float):
        sleeps.append(delay)
        clock["now"] += delay

    monkeypatch.setattr(llm_client.time, "monotonic", lambda: clock["now"])
    monkeypatch.setattr(llm_client.asyncio, "sleep", fake_sleep)
    s = Settings(
        _env_file=None,
        LLM_API_KEY="gsk_fake_test_key_1234567890",
        LLM_MODEL="openai/gpt-oss-120b",
        LLM_FALLBACK_MODEL="openai/gpt-oss-20b",
        LLM_TPM_LIMIT=8000,
        LLM_USER_MAX_WAIT_SECONDS=8.0,
    )
    monkeypatch.setattr(llm_client, "get_settings", lambda: s)
    llm_client.reset_llm_state()

    # Primary used 7000 tokens 10s ago -> 50s wait (> 8.0s); fallback is empty.
    llm_client._state.record_tpm_usage("openai/gpt-oss-120b", 7000, now=990.0)
    client = _TrackingClient(lambda kw: ("from-fallback", 100, {}))
    out = await llm_client.generate_text("hello", max_tokens=500, client=client)
    assert out == "from-fallback"
    assert client.models_called == ["openai/gpt-oss-20b"]
    assert sleeps == []
    assert llm_client.get_last_call_metadata() == {
        "model_used": "openai/gpt-oss-20b",
        "fallback_used": True,
    }


@pytest.mark.asyncio
async def test_tpm_pacing_fails_fast_when_both_models_saturated(monkeypatch):
    clock = {"now": 1000.0}
    sleeps: list[float] = []

    async def fake_sleep(delay: float):
        sleeps.append(delay)

    monkeypatch.setattr(llm_client.time, "monotonic", lambda: clock["now"])
    monkeypatch.setattr(llm_client.asyncio, "sleep", fake_sleep)
    s = Settings(
        _env_file=None,
        LLM_API_KEY="gsk_fake_test_key_1234567890",
        LLM_MODEL="openai/gpt-oss-120b",
        LLM_FALLBACK_MODEL="openai/gpt-oss-20b",
        LLM_TPM_LIMIT=8000,
        LLM_USER_MAX_WAIT_SECONDS=8.0,
    )
    monkeypatch.setattr(llm_client, "get_settings", lambda: s)
    llm_client.reset_llm_state()

    llm_client._state.record_tpm_usage("openai/gpt-oss-120b", 7000, now=990.0)
    llm_client._state.record_tpm_usage("openai/gpt-oss-20b", 7000, now=980.0)
    client = _TrackingClient(lambda kw: ("never", 100, {}))
    with pytest.raises(llm_client.LLMRateLimited) as exc_info:
        await llm_client.generate_text("hello", max_tokens=500, client=client)
    assert client.models_called == []
    assert sleeps == []
    assert exc_info.value.retry_after == pytest.approx(40.0)


@pytest.mark.asyncio
async def test_tpm_pacing_background_call_waits_up_to_max_wait(monkeypatch):
    clock = {"now": 1000.0}
    sleeps: list[float] = []

    async def fake_sleep(delay: float):
        sleeps.append(delay)
        clock["now"] += delay

    monkeypatch.setattr(llm_client.time, "monotonic", lambda: clock["now"])
    monkeypatch.setattr(llm_client.asyncio, "sleep", fake_sleep)
    s = Settings(
        _env_file=None,
        LLM_API_KEY="gsk_fake_test_key_1234567890",
        LLM_MODEL="openai/gpt-oss-120b",
        LLM_FALLBACK_MODEL="openai/gpt-oss-20b",
        LLM_TPM_LIMIT=8000,
        LLM_USER_MAX_WAIT_SECONDS=8.0,
        LLM_MAX_WAIT_SECONDS=30.0,
    )
    monkeypatch.setattr(llm_client, "get_settings", lambda: s)
    llm_client.reset_llm_state()

    # Wait needed = 20s (> 8s user limit, <= 30s background limit).
    llm_client._state.record_tpm_usage("openai/gpt-oss-120b", 7000, now=960.0)
    client = _TrackingClient(lambda kw: ("bg-ok", 100, {}))
    out = await llm_client.generate_text("hello", max_tokens=500, client=client, allow_wait=True)
    assert out == "bg-ok"
    assert client.models_called == ["openai/gpt-oss-120b"]
    assert sleeps == [pytest.approx(20.0)]


def test_tpm_window_expiry_and_429_header_update(monkeypatch):
    clock = {"now": 1000.0}
    monkeypatch.setattr(llm_client.time, "monotonic", lambda: clock["now"])
    llm_client.reset_llm_state()

    llm_client._state.record_tpm_usage("m1", 6000, now=1000.0)
    assert llm_client._state.tpm_used("m1", now=1059.0) == 6000
    assert llm_client._state.tpm_used("m1", now=1060.0) == 0

    # Real 429 header updates override window until reset_seconds expires.
    llm_client._state.record_tpm_from_headers("m1", 8000, remaining_tokens=500, reset_seconds=12.0)
    assert llm_client._state.tpm_used("m1", now=1001.0) == 7500
    assert llm_client._state.tpm_wait_seconds("m1", 2000, 8000, now=1001.0) == pytest.approx(11.0)
    assert llm_client._state.tpm_wait_seconds("m1", 2000, 8000, now=1013.0) == 0.0


@pytest.mark.asyncio
async def test_429_headers_update_tpm_window_and_metrics_track_estimates(monkeypatch, caplog):
    clock = {"now": 1000.0}
    monkeypatch.setattr(llm_client.time, "monotonic", lambda: clock["now"])
    s = Settings(
        _env_file=None,
        LLM_API_KEY="gsk_fake_test_key_1234567890",
        LLM_MODEL="openai/gpt-oss-120b",
        LLM_FALLBACK_MODEL="openai/gpt-oss-20b",
        LLM_TPM_LIMIT=8000,
        LLM_MAX_RETRIES=0,
    )
    monkeypatch.setattr(llm_client, "get_settings", lambda: s)
    llm_client.reset_llm_state()

    req = httpx.Request("POST", "https://api.groq.com/openai/v1/chat/completions")
    resp = httpx.Response(
        429,
        headers={
            "retry-after": "15",
            "x-ratelimit-remaining-tokens": "400",
            "x-ratelimit-reset-tokens": "15s",
        },
        request=req,
    )

    def _handler(kw):
        if kw["model"] == "openai/gpt-oss-120b":
            return RateLimitError("TPM reached", response=resp, body=None)
        return ("recovered", 300, {"x-ratelimit-remaining-tokens": "7700"})

    client = _TrackingClient(_handler)
    with caplog.at_level("INFO"):
        out = await llm_client.generate_text("A" * 350, max_tokens=200, client=client)
    assert out == "recovered"
    assert llm_client._state.tpm_used("openai/gpt-oss-120b", now=1001.0) == 7600
    snap = llm_client.get_llm_metrics().snapshot()
    assert snap["estimated_prompt_tokens"] == 100
    assert snap["actual_prompt_tokens"] == 150
    assert snap["actual_completion_tokens"] == 150
    assert any(
        "est_prompt_tokens=100 actual_prompt_tokens=150" in r.getMessage() for r in caplog.records
    )
