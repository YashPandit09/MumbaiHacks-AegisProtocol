"""Hermetic tests for per-model cooldown, RPD quota fallback, rate-limit headers, and metadata."""

from __future__ import annotations

import json
import time
from types import SimpleNamespace

import httpx
import pytest
from fastapi.testclient import TestClient
from openai import RateLimitError
from pydantic import BaseModel

from backend.config import Settings
from backend.db import database as db_mod
from backend.routers import health as health_router
from backend.services import llm_client
from main import app as root_app


class _Sample(BaseModel):
    verdict: str
    score: float


def _make_429(message: str, headers: dict[str, str]) -> RateLimitError:
    req = httpx.Request("POST", "https://api.groq.com/openai/v1/chat/completions")
    resp = httpx.Response(429, headers=headers, request=req)
    return RateLimitError(message, response=resp, body=None)


def _ok_resp(payload: dict, headers: dict[str, str] | None = None):
    obj = SimpleNamespace(
        choices=[SimpleNamespace(message=SimpleNamespace(content=json.dumps(payload)))],
        usage=SimpleNamespace(prompt_tokens=10, completion_tokens=5, total_tokens=15),
    )
    if headers is not None:
        obj.headers = headers
    return obj


@pytest.mark.asyncio
async def test_rpd_429_on_primary_falls_back_immediately(monkeypatch, fake_llm_factory):
    """429 with 'requests per day' / RPD on primary skips retries and uses fallback immediately."""
    sleeps: list[float] = []

    async def fake_sleep(d: float):
        sleeps.append(d)

    monkeypatch.setattr(llm_client.asyncio, "sleep", fake_sleep)
    monkeypatch.setattr(
        llm_client,
        "get_settings",
        lambda: Settings(
            _env_file=None,
            LLM_API_KEY="gsk_fake_test_key_1234567890",
            LLM_MODEL="openai/gpt-oss-120b",
            LLM_FALLBACK_MODEL="openai/gpt-oss-20b",
            LLM_MAX_RETRIES=2,
            LLM_MAX_WAIT_SECONDS=30.0,
        ),
    )
    llm_client.reset_llm_state()

    called_models: list[str] = []

    async def fake_create(**kwargs):
        model = kwargs["model"]
        called_models.append(model)
        if model == "openai/gpt-oss-120b":
            raise _make_429(
                "Rate limit reached: requests per day (RPD): Limit 100, Used 100",
                {
                    "retry-after": "58",
                    "x-ratelimit-remaining-requests": "0",
                    "x-ratelimit-remaining-tokens": "5000",
                    "x-ratelimit-reset-requests": "14m24s",
                },
            )
        return _ok_resp(
            {"verdict": "True", "score": 0.9},
            headers={
                "x-ratelimit-remaining-requests": "99",
                "x-ratelimit-remaining-tokens": "7900",
                "x-ratelimit-reset-requests": "10s",
            },
        )

    fake = fake_llm_factory([])
    fake.chat.completions.create = fake_create

    result = await llm_client.generate_json("check", _Sample, client=fake)
    assert result.verdict == "True"
    assert called_models == ["openai/gpt-oss-120b", "openai/gpt-oss-20b"]
    assert sleeps == []
    meta = llm_client.get_last_call_metadata()
    assert meta == {"model_used": "openai/gpt-oss-20b", "fallback_used": True}
    rl = llm_client.get_rate_limit_status()
    assert rl["openai/gpt-oss-120b"]["remaining_requests"] == 0
    assert rl["openai/gpt-oss-20b"]["remaining_requests"] == 99


@pytest.mark.asyncio
async def test_both_models_exhausted_fails_fast_with_shortest_retry_after(
    monkeypatch, fake_llm_factory
):
    """When both primary and fallback are exhausted, fail fast with the shortest Retry-After."""
    monkeypatch.setattr(
        llm_client,
        "get_settings",
        lambda: Settings(
            _env_file=None,
            LLM_API_KEY="gsk_fake_test_key_1234567890",
            LLM_MODEL="openai/gpt-oss-120b",
            LLM_FALLBACK_MODEL="openai/gpt-oss-20b",
            LLM_MAX_RETRIES=0,
            LLM_MAX_WAIT_SECONDS=30.0,
        ),
    )
    llm_client.reset_llm_state()

    async def fake_create(**kwargs):
        if kwargs["model"] == "openai/gpt-oss-120b":
            raise _make_429("requests per day (RPD): Limit 100", {"retry-after": "58"})
        raise _make_429("rate limited", {"retry-after": "42"})

    fake = fake_llm_factory([])
    fake.chat.completions.create = fake_create

    with pytest.raises(llm_client.LLMRateLimited) as exc_info:
        await llm_client.generate_json("check", _Sample, client=fake)
    assert exc_info.value.retry_after is not None
    assert 40.0 <= exc_info.value.retry_after <= 42.1


@pytest.mark.asyncio
async def test_cooldown_on_model_a_does_not_block_model_b(monkeypatch, fake_llm_factory):
    """A cooldown on model A must not delay or fail direct calls to model B."""
    sleeps: list[float] = []

    async def fake_sleep(d: float):
        sleeps.append(d)

    monkeypatch.setattr(llm_client.asyncio, "sleep", fake_sleep)
    monkeypatch.setattr(
        llm_client,
        "get_settings",
        lambda: Settings(
            _env_file=None,
            LLM_API_KEY="gsk_fake_test_key_1234567890",
            LLM_MODEL="model-a",
            LLM_FALLBACK_MODEL="model-b",
            LLM_MAX_RETRIES=0,
            LLM_MAX_WAIT_SECONDS=5.0,
        ),
    )
    llm_client.reset_llm_state()
    llm_client._set_cooldown(55.0, model="model-a")
    assert llm_client._get_cooldown_remaining("model-a") > 50.0
    assert llm_client._get_cooldown_remaining("model-b") == 0.0

    fake = fake_llm_factory([_ok_resp({"verdict": "False", "score": 0.8})])
    res = await llm_client.generate_json("check", _Sample, model="model-b", client=fake)
    assert res.verdict == "False"
    assert sleeps == []
    assert llm_client.get_last_call_metadata() == {"model_used": "model-b", "fallback_used": False}


def test_per_model_cooldown_expiry(monkeypatch):
    """Per-model cooldown expires once monotonic clock passes cooldown_until."""
    llm_client.reset_llm_state()
    now = time.monotonic()
    monkeypatch.setattr(llm_client.time, "monotonic", lambda: now)
    llm_client._set_cooldown(5.0, model="model-x")
    assert llm_client._get_cooldown_remaining("model-x") == 5.0
    monkeypatch.setattr(llm_client.time, "monotonic", lambda: now + 6.0)
    assert llm_client._get_cooldown_remaining("model-x") == 0.0


def test_readyz_reports_per_model_remaining_requests(monkeypatch):
    """/api/readyz exposes last-seen rate-limit remaining_requests per model without secrets."""
    s = Settings(
        _env_file=None,
        DEMO_MODE=True,
        LLM_API_KEY="gsk_fake_test_key_1234567890",
    )
    monkeypatch.setattr(health_router, "get_settings", lambda: s)
    llm_client.reset_llm_state()
    llm_client.get_llm_metrics().record_rate_limits(
        "openai/gpt-oss-120b",
        {"remaining_requests": 0, "remaining_tokens": 4200, "reset_requests": "12m"},
    )
    llm_client.get_llm_metrics().record_rate_limits(
        "openai/gpt-oss-20b",
        {"remaining_requests": 87, "remaining_tokens": 7500, "reset_requests": "5s"},
    )
    client = TestClient(root_app)
    resp = client.get("/api/readyz")
    assert resp.status_code == 200
    body = resp.json()
    rl = body["dependencies"]["llm_rate_limits"]
    assert rl["openai/gpt-oss-120b"]["remaining_requests"] == 0
    assert rl["openai/gpt-oss-20b"]["remaining_requests"] == 87
    assert "gsk_fake_test_key_1234567890" not in json.dumps(body)


def test_claim_status_contract_includes_model_used_and_fallback_used(monkeypatch):
    """GET /api/claims/{id} exposes model_used and fallback_used alongside existing keys."""
    monkeypatch.setattr(db_mod, "_get_supabase", lambda: None)
    claim = db_mod.insert_claim(
        claim_hash="hash-model-used-contract",
        claim_text="Model metadata contract test",
        normalized_text="model metadata contract test",
    )
    db_mod.update_claim_final_result(
        claim_id=claim["id"],
        verdict="True",
        confidence=0.85,
        severity="Low",
        reasoning="Grounded check.",
        search_provider="tavily",
        grounded=True,
        model_used="openai/gpt-oss-20b",
        fallback_used=True,
    )
    client = TestClient(root_app)
    resp = client.get(f"/api/claims/{claim['id']}")
    assert resp.status_code == 200
    data = resp.json()
    assert data["model_used"] == "openai/gpt-oss-20b"
    assert data["fallback_used"] is True
    assert data["search_provider"] == "tavily"
    assert data["grounded"] is True
