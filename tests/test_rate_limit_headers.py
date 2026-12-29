"""Hermetic tests for live rate-limit header capture, duration parsing, and show_rate_headers.py."""

from __future__ import annotations

import json
from types import SimpleNamespace

import httpx
import pytest
from openai import RateLimitError

from backend.config import Settings
from backend.services import llm_client
from scripts import show_rate_headers


class _FakeRawResponse:
    def __init__(self, headers: dict[str, str], parsed_obj):
        self.headers = httpx.Headers(headers)
        self._parsed = parsed_obj

    def parse(self):
        return self._parsed


class _FakeRawClient:
    def __init__(self, headers: dict[str, str], content: str = '{"ok": true}', exc=None):
        self.calls = 0
        self._headers = headers
        self._content = content
        self._exc = exc
        self.chat = SimpleNamespace(
            completions=SimpleNamespace(
                with_raw_response=SimpleNamespace(create=self._raw_create),
                create=self._forbidden_direct_create,
            )
        )

    async def _raw_create(self, **kwargs):
        self.calls += 1
        if self._exc is not None:
            raise self._exc
        parsed = SimpleNamespace(
            choices=[SimpleNamespace(message=SimpleNamespace(content=self._content))],
            usage=SimpleNamespace(prompt_tokens=12, completion_tokens=4, total_tokens=16),
        )
        return _FakeRawResponse(self._headers, parsed)

    async def _forbidden_direct_create(self, **kwargs):
        raise AssertionError("Expected with_raw_response.create() to be used")

    async def close(self):
        return None


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("7.66s", 7.66),
        ("2m59.56s", 179.56),
        ("12m", 720.0),
        ("1h2m3s", 3723.0),
        ("250ms", 0.25),
        ("60", 60.0),
        ("  1M30S ", 90.0),
        ("invalid", None),
        ("-5", None),
        ("", None),
    ],
)
def test_parse_duration_seconds(raw: str, expected):
    result = llm_client.parse_duration_seconds(raw)
    if expected is None:
        assert result is None
    else:
        assert result == pytest.approx(expected)


def test_extract_rate_limit_headers_case_insensitive():
    headers = {
        "Retry-After": "12.5",
        "X-RateLimit-Limit-Requests": "100",
        "X-RateLimit-Limit-Tokens": "8000",
        "X-RateLimit-Remaining-Requests": "84",
        "X-RateLimit-Remaining-Tokens": "5120",
        "X-RateLimit-Reset-Requests": "2m59.56s",
        "X-RateLimit-Reset-Tokens": "7.66s",
        "Authorization": "Bearer secret-should-not-parse",
    }
    parsed = llm_client._extract_rate_limit_headers(headers)
    assert parsed == {
        "limit_requests": 100,
        "limit_tokens": 8000,
        "remaining_requests": 84,
        "remaining_tokens": 5120,
        "reset_requests": "2m59.56s",
        "reset_requests_seconds": pytest.approx(179.56),
        "reset_tokens": "7.66s",
        "reset_tokens_seconds": pytest.approx(7.66),
        "retry_after": pytest.approx(12.5),
    }


@pytest.mark.asyncio
async def test_with_raw_response_captures_headers_on_success_and_error(monkeypatch):
    s = Settings(
        _env_file=None,
        LLM_API_KEY="gsk_fake_test_key_1234567890",
        LLM_MODEL="openai/gpt-oss-120b",
        LLM_FALLBACK_MODEL="openai/gpt-oss-120b",
        LLM_MAX_RETRIES=0,
    )
    monkeypatch.setattr(llm_client, "get_settings", lambda: s)
    llm_client.reset_llm_state()

    ok_client = _FakeRawClient(
        {
            "x-ratelimit-limit-requests": "100",
            "x-ratelimit-limit-tokens": "8000",
            "x-ratelimit-remaining-requests": "95",
            "x-ratelimit-remaining-tokens": "6200",
            "x-ratelimit-reset-requests": "12m",
            "x-ratelimit-reset-tokens": "7.66s",
        },
        content="ok",
    )
    out = await llm_client.generate_text("ping", client=ok_client)
    assert out == "ok"
    assert ok_client.calls == 1
    snap = llm_client.get_rate_limit_status()["openai/gpt-oss-120b"]
    assert snap["limit_requests"] == 100
    assert snap["limit_tokens"] == 8000
    assert snap["remaining_requests"] == 95
    assert snap["remaining_tokens"] == 6200
    assert snap["reset_requests_seconds"] == pytest.approx(720.0)
    assert snap["reset_tokens_seconds"] == pytest.approx(7.66)

    req = httpx.Request("POST", "https://api.groq.com/openai/v1/chat/completions")
    resp = httpx.Response(
        429,
        headers={
            "Retry-After": "9",
            "X-RateLimit-Remaining-Requests": "0",
            "X-RateLimit-Remaining-Tokens": "120",
            "X-RateLimit-Reset-Tokens": "250ms",
        },
        request=req,
    )
    err_client = _FakeRawClient({}, exc=RateLimitError("TPM hit", response=resp, body=None))
    with pytest.raises(llm_client.LLMRateLimited):
        await llm_client.generate_text("ping", client=err_client)
    snap2 = llm_client.get_rate_limit_status()["openai/gpt-oss-120b"]
    assert snap2["remaining_requests"] == 0
    assert snap2["remaining_tokens"] == 120
    assert snap2["reset_tokens_seconds"] == pytest.approx(0.25)


@pytest.mark.asyncio
async def test_preflight_reports_calls_and_tokens_and_handles_missing_headers(monkeypatch):
    s = Settings(
        _env_file=None,
        LLM_API_KEY="gsk_fake_test_key_1234567890",
        LLM_MODEL="openai/gpt-oss-120b",
    )
    monkeypatch.setattr(llm_client, "get_settings", lambda: s)
    llm_client.reset_llm_state()

    hdr_client = _FakeRawClient(
        {"x-ratelimit-remaining-requests": "42", "x-ratelimit-remaining-tokens": "6500"},
        content="ok",
    )
    ok, rem, msg = await llm_client.preflight_quota(9, needed_tokens=22500, client=hdr_client)
    assert ok is True
    assert rem == 42
    assert (
        msg == "need ~9 calls / ~22500 tokens, provider reports 42 requests / 6500 tokens remaining"
    )

    empty_client = _FakeRawClient({}, content="ok")
    ok2, rem2, msg2 = await llm_client.preflight_quota(9, needed_tokens=22500, client=empty_client)
    assert ok2 is True
    assert rem2 is None
    assert "did not report remaining" in msg2


def test_show_rate_headers_refuses_demo_and_missing_key(monkeypatch, capsys):
    s_demo = Settings(_env_file=None, DEMO_MODE=True, LLM_API_KEY="gsk_fake_test_key_1234567890")
    monkeypatch.setattr(show_rate_headers, "get_settings", lambda: s_demo)
    assert show_rate_headers.main([]) == 2
    assert "DEMO_MODE" in capsys.readouterr().err

    s_missing = Settings(_env_file=None, DEMO_MODE=False, LLM_API_KEY=None)
    monkeypatch.setattr(show_rate_headers, "get_settings", lambda: s_missing)
    assert show_rate_headers.main([]) == 2
    assert "LLM_API_KEY" in capsys.readouterr().err


def test_show_rate_headers_prints_only_allowed_headers(monkeypatch, capsys):
    s = Settings(_env_file=None, DEMO_MODE=False, LLM_API_KEY="gsk_fake_test_key_1234567890")
    monkeypatch.setattr(show_rate_headers, "get_settings", lambda: s)
    monkeypatch.setattr(llm_client, "get_settings", lambda: s)

    fake = _FakeRawClient(
        {
            "Authorization": "Bearer DO_NOT_PRINT_SECRET",
            "Set-Cookie": "session=DO_NOT_PRINT_COOKIE",
            "X-Request-Id": "req-hidden",
            "Retry-After": "4.5",
            "X-RateLimit-Limit-Tokens": "8000",
            "X-RateLimit-Remaining-Tokens": "7980",
            "X-RateLimit-Reset-Tokens": "150ms",
        },
        content="BODY_MUST_NOT_APPEAR",
    )
    monkeypatch.setattr(llm_client, "make_async_client", lambda: fake)
    rc = show_rate_headers.main([])
    out = capsys.readouterr().out
    assert rc == 0
    assert fake.calls == 1
    assert "retry-after: 4.5" in out
    assert "x-ratelimit-limit-tokens: 8000" in out
    assert "x-ratelimit-remaining-tokens: 7980" in out
    assert "x-ratelimit-reset-tokens: 150ms" in out
    assert "DO_NOT_PRINT_SECRET" not in out
    assert "DO_NOT_PRINT_COOKIE" not in out
    assert "req-hidden" not in out
    assert "BODY_MUST_NOT_APPEAR" not in out
    parsed_line = [ln for ln in out.splitlines() if ln.startswith("parsed: ")][0]
    parsed = json.loads(parsed_line.split("parsed: ", 1)[1])
    assert parsed["limit_tokens"] == 8000
    assert parsed["reset_tokens_seconds"] == pytest.approx(0.15)
