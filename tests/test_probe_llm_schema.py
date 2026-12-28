"""Hermetic fake-transport tests for scripts/probe_llm_schema.py."""

from __future__ import annotations

import json
from types import SimpleNamespace

import httpx
import pytest
from openai import AuthenticationError, BadRequestError, RateLimitError

from scripts import probe_llm_schema as probe


def _http_err(cls, status: int, message: str, body=None):
    req = httpx.Request("POST", "https://api.groq.com/openai/v1/chat/completions")
    resp = httpx.Response(status, request=req)
    return cls(message, response=resp, body=body)


def _ok_resp(text: str = '{"ok": true}'):
    return SimpleNamespace(
        choices=[SimpleNamespace(message=SimpleNamespace(content=text))],
    )


def _fake_client(handler):
    async def _noop():
        return None

    return SimpleNamespace(
        chat=SimpleNamespace(completions=SimpleNamespace(create=handler)),
        close=_noop,
    )


@pytest.mark.asyncio
async def test_probe_classifies_all_result_types_and_never_bisects_non_schema(capsys):
    """Covers PASS, SCHEMA_REJECTED, GENERATION_FAILED, QUOTA, AUTH, OTHER."""
    calls: list[dict] = []

    async def handler(**kwargs):
        calls.append(kwargs)
        n = len(calls)
        if n == 1:
            return _ok_resp('{"queries":["a"]}')
        if n == 2:
            # GENERATION_FAILED: must NOT bisect
            raise _http_err(
                BadRequestError,
                400,
                "Failed to generate JSON. Please adjust your prompt. See 'failed_generation'",
                body={"error": {"failed_generation": "broken { json " + ("x" * 250)}},
            )
        if n == 3:
            # SCHEMA_REJECTED: triggers bisection
            raise _http_err(
                BadRequestError,
                400,
                "Invalid response_format json_schema: strict flag unsupported",
            )
        if n == 4:
            # First bisection variant ('no strict flag') passes
            return _ok_resp('{"items":[]}')
        if n == 5:
            raise _http_err(AuthenticationError, 401, "Invalid API key")
        raise RuntimeError("unexpected transport boom")

    rows, stopped, total = await probe.run_probe_suite(
        schemas=probe.SCHEMAS[:5],
        model="openai/gpt-oss-120b",
        max_calls=12,
        pause_seconds=0.0,
        client=_fake_client(handler),
    )
    assert stopped is False
    assert total == 6
    by_name = {r["schema"]: r for r in rows}
    assert by_name["judge_verdict"]["result"] == "PASS"
    assert by_name["judge_verdict"]["calls"] == 1
    assert by_name["query_list"]["result"] == "GENERATION_FAILED"
    assert by_name["query_list"]["calls"] == 1
    assert len(by_name["query_list"]["detail"]) <= 200
    assert by_name["trending"]["result"] == "SCHEMA_REJECTED"
    assert "no strict flag" in by_name["trending"]["detail"]
    assert by_name["trending"]["calls"] == 2
    assert by_name["personal_risk"]["result"] == "AUTH"
    assert by_name["explain_claim"]["result"] == "OTHER"
    # Verify reasoning models get generous max_completion_tokens
    assert calls[0]["max_completion_tokens"] == probe.DEFAULT_JUDGE_MAX_COMPLETION_TOKENS
    table = probe.format_summary_table(rows)
    assert "| Schema | Result Class | Detail | Calls Used |" in table


@pytest.mark.asyncio
async def test_probe_stops_immediately_on_first_quota_without_bisection(capsys):
    calls = 0

    async def handler(**kwargs):
        nonlocal calls
        calls += 1
        raise _http_err(RateLimitError, 429, "requests per day (RPD): Limit 100, Used 100")

    rows, stopped, total = await probe.run_probe_suite(
        schemas=probe.SCHEMAS,
        model="openai/gpt-oss-120b",
        max_calls=12,
        pause_seconds=0.0,
        client=_fake_client(handler),
    )
    assert stopped is True
    assert total == 1
    assert calls == 1
    assert len(rows) == 1
    assert rows[0]["result"] == "QUOTA"
    out = capsys.readouterr().out
    assert "STOPPED: provider quota exhausted" in out


@pytest.mark.asyncio
async def test_probe_respects_max_calls_and_never_drops_sole_property():
    # SearchQueriesSchema has only 1 property ('queries'); must return None.
    assert probe._variant_without_property(probe.SearchQueriesSchema, "queries") is None

    calls = 0

    async def handler(**kwargs):
        nonlocal calls
        calls += 1
        raise _http_err(BadRequestError, 400, "Invalid json_schema format")

    rows, stopped, total = await probe.run_probe_suite(
        schemas=probe.SCHEMAS,
        model="openai/gpt-oss-120b",
        max_calls=3,
        pause_seconds=0.0,
        client=_fake_client(handler),
    )
    assert stopped is False
    assert total == 3
    assert calls == 3
    assert json.loads(json.dumps(rows))  # serializable
