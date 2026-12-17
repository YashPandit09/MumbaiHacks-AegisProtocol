"""Chain-of-thought leak test.

Verifies that the LLM's raw chain-of-thought (reasoning / reasoning_content /
thinking fields) never leaks into any API response body or log record.
"""

from __future__ import annotations

import importlib
import json
import logging
import os
from types import SimpleNamespace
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
        return SimpleNamespace(
            choices=[
                SimpleNamespace(
                    message=SimpleNamespace(
                        content="The claim is False.",
                        reasoning_content=f"CHAIN_OF_THOUGHT_CANARY:{self.canary}",
                        thinking=f"THINKING_CANARY:{self.canary}",
                    )
                )
            ],
            usage=None,
        )

    async def close(self):
        return None


class _CanaryClient:
    """Fake async client that returns canary-laden completions."""

    def __init__(self, canary: str):
        self.chat = SimpleNamespace(completions=_CanaryCompletions(canary))

    async def close(self):
        return None


def test_cot_leak_never_reaches_api_response(monkeypatch):
    """reasoning_content / reasoning / thinking canary must not appear in API response."""
    canary = "SECRET_CHAIN_OF_THOUGHT_12345"

    monkeypatch.setattr(
        llm_client,
        "make_async_client",
        lambda timeout=None: _CanaryClient(canary),
    )

    import backend.config as config_module

    config_module.get_settings.cache_clear()
    orig_model_config = dict(config_module.Settings.model_config)
    config_module.Settings.model_config = {
        **orig_model_config,
        "env_file": None,
    }
    old_env = os.environ.copy()
    os.environ.clear()
    os.environ["LLM_API_KEY"] = "gsk_test1234567890abcdef"
    os.environ["DEMO_MODE"] = "false"

    try:
        import main as root_main_module

        importlib.reload(config_module)
        importlib.reload(root_main_module)

        client = TestClient(root_main_module.app)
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
        assert "thinking" not in response_text.lower()
        assert '"reasoning"' not in response_text
    finally:
        os.environ.clear()
        os.environ.update(old_env)
        config_module.Settings.model_config = orig_model_config
        config_module.get_settings.cache_clear()


def test_cot_leak_never_reaches_logs(monkeypatch, caplog):
    """reasoning_content / reasoning / thinking canary must not appear in logs."""
    canary = "SECRET_CHAIN_OF_THOUGHT_67890"

    monkeypatch.setattr(
        llm_client,
        "make_async_client",
        lambda timeout=None: _CanaryClient(canary),
    )

    import backend.config as config_module

    config_module.get_settings.cache_clear()
    orig_model_config = dict(config_module.Settings.model_config)
    config_module.Settings.model_config = {
        **orig_model_config,
        "env_file": None,
    }
    old_env = os.environ.copy()
    os.environ.clear()
    os.environ["LLM_API_KEY"] = "gsk_test1234567890abcdef"
    os.environ["DEMO_MODE"] = "false"

    try:
        import main as root_main_module

        importlib.reload(config_module)
        importlib.reload(root_main_module)

        with caplog.at_level(logging.DEBUG):
            client = TestClient(root_main_module.app)
            client.post(
                "/api/claims/submit",
                json={"claim_text": "The Earth orbits the Sun."},
            )

        log_text = "\n".join(r.getMessage() for r in caplog.records)
        assert canary not in log_text, (
            f"Canary {canary!r} leaked into logs: {log_text[:500]}"
        )
        assert "reasoning_content" not in log_text
    finally:
        os.environ.clear()
        os.environ.update(old_env)
        config_module.Settings.model_config = orig_model_config
        config_module.get_settings.cache_clear()
