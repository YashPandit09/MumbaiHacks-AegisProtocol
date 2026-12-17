"""Chain-of-thought leak test.

Verifies that the LLM's raw chain-of-thought (reasoning / reasoning_content /
thinking fields) never leaks into any API response or log line.
"""

from __future__ import annotations

import json
import logging
from typing import Any, Dict, List

import pytest
from fastapi.testclient import TestClient

from backend.services import llm_client


class _CanaryCompletions:
    """Fake completions that embed a canary string in reasoning fields."""

    def __init__(self, canary: str):
        self.canary = canary
        self.calls: List[Dict[str, Any]] = []

    async def create(self, **kwargs):
        self.calls.append(kwargs)
        # Return a response where reasoning_content contains the canary,
        # but content is clean.
        return type(
            "Response",
            (),
            {
                "choices": [
                    type(
                        "Choice",
                        (),
                        {
                            "message": type(
                                "Message",
                                (),
                                {
                                    "content": "The claim is False.",
                                    "reasoning_content": f"CHAIN_OF_THOUGHT_CANARY:{self.canary}",
                                },
                            )()
                        },
                    )()
                ],
                "usage": None,
            },
        )()

    async def close(self):
        return None


class _CanaryClient:
    def __init__(self, canary: str):
        self.chat = type("Chat", (), {"completions": _CanaryCompletions(canary)})()

    async def close(self):
        return None


def test_reasoning_content_never_leaks_into_api_response(monkeypatch):
    """reasoning_content / reasoning / thinking canary must not appear in API responses."""
    canary = "SECRET_CHAIN_OF_THOUGHT_12345"

    monkeypatch.setattr(
        llm_client,
        "make_async_client",
        lambda timeout=None: _CanaryClient(canary),
    )

    # Force Settings to ignore .env
    from backend.config import Settings, get_settings

    get_settings.cache_clear()
    orig_mc = dict(Settings.model_config)
    Settings.model_config = {**orig_mc, "env_file": None}
    os_env = {}
    import os

    for k in ("LLM_API_KEY", "DEMO_MODE"):
        os_env[k] = os.environ.get(k)
        os.environ[k] = "gsk_test1234567890abcdef" if k == "LLM_API_KEY" else "false"

    try:
        from main import app

        client = TestClient(app)
        resp = client.post(
            "/api/claims/submit",
            json={"claim_text": "The Earth orbits the Sun."},
        )
        body = resp.json()
        response_text = json.dumps(body)
        assert canary not in response_text, (
            f"Canary {canary!r} leaked into API response: {response_text[:200]}"
        )
        assert "reasoning_content" not in response_text
        assert '"reasoning"' not in response_text
        assert '"thinking"' not in response_text
    finally:
        Settings.model_config = orig_mc
        get_settings.cache_clear()
        for k, v in os_env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v


def test_reasoning_content_never_leaks_into_logs(monkeypatch, caplog):
    """reasoning_content / reasoning / thinking canary must not appear in logs."""
    canary = "SECRET_CHAIN_OF_THOUGHT_67890"

    monkeypatch.setattr(
        llm_client,
        "make_async_client",
        lambda timeout=None: _CanaryClient(canary),
    )

    from backend.config import Settings, get_settings

    get_settings.cache_clear()
    orig_mc = dict(Settings.model_config)
    Settings.model_config = {**orig_mc, "env_file": None}
    import os

    os_env = {}
    for k in ("LLM_API_KEY", "DEMO_MODE"):
        os_env[k] = os.environ.get(k)
        os.environ[k] = "gsk_test1234567890abcdef" if k == "LLM_API_KEY" else "false"

    try:
        with caplog.at_level(logging.DEBUG):
            from main import app

            client = TestClient(app)
            client.post(
                "/api/claims/submit",
                json={"claim_text": "The Earth orbits the Sun."},
            )

        log_text = "\n".join(r.getMessage() for r in caplog.records)
        assert canary not in log_text, f"Canary {canary!r} leaked into logs: {log_text[:500]}"
        assert "reasoning_content" not in log_text
    finally:
        Settings.model_config = orig_mc
        get_settings.cache_clear()
        for k, v in os_env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
