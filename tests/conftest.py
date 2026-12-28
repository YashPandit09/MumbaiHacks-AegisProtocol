"""Shared test fixtures and hermetic network-blocking guard."""

from __future__ import annotations

import os
import socket
from types import SimpleNamespace
from typing import Any, Callable, Dict, List, Optional

import pytest

from backend.config import Settings, _is_placeholder, get_settings
from backend.services.search_client import (
    SearchProvider,
    SearchResult,
    dedupe_and_normalize_results,
)


# ---------------------------------------------------------------------------
# Hermetic network guard (forbids all external network connections in tests)
# ---------------------------------------------------------------------------


@pytest.fixture(autouse=True)
def _reset_rate_limiter_per_test():
    """Keep per-IP rate-limit buckets isolated across tests."""
    from backend import main as backend_main

    backend_main.reset_rate_limiter()
    yield
    backend_main.reset_rate_limiter()


@pytest.fixture(autouse=True)
def _block_external_network(monkeypatch):
    """Fail any test that attempts to open an external TCP connection or DNS lookup."""
    orig_connect = socket.socket.connect
    orig_create_connection = socket.create_connection
    orig_getaddrinfo = socket.getaddrinfo

    def _is_loopback_host(host) -> bool:
        if host is None:
            return True
        if isinstance(host, bytes):
            host = host.decode("utf-8", errors="replace")
        return str(host).strip().lower() in ("127.0.0.1", "::1", "localhost", "", "0.0.0.0")

    def _is_loopback(address) -> bool:
        if isinstance(address, tuple) and address:
            return _is_loopback_host(address[0])
        return False

    def _guarded_connect(self, address):
        # Allow AF_UNIX and loopback (needed by asyncio's Windows socketpair & TestClient)
        if getattr(self, "family", None) == getattr(socket, "AF_UNIX", -1) or _is_loopback(address):
            return orig_connect(self, address)
        raise RuntimeError(f"Network connection blocked in tests: {address!r}")

    def _guarded_create_connection(address, *args, **kwargs):
        if _is_loopback(address):
            return orig_create_connection(address, *args, **kwargs)
        raise RuntimeError(f"Network connection blocked in tests: {address!r}")

    def _guarded_getaddrinfo(host, port, *args, **kwargs):
        if _is_loopback_host(host):
            return orig_getaddrinfo(host, port, *args, **kwargs)
        raise RuntimeError(f"DNS lookup blocked in tests: {host!r}:{port!r}")

    monkeypatch.setattr(socket.socket, "connect", _guarded_connect)
    monkeypatch.setattr(socket, "create_connection", _guarded_create_connection)
    monkeypatch.setattr(socket, "getaddrinfo", _guarded_getaddrinfo)


# ---------------------------------------------------------------------------
# Hermetic test environment: never read the developer's .env in tests
# ---------------------------------------------------------------------------

_SENSITIVE_ENV_VARS = [
    "LLM_API_KEY",
    "TAVILY_API_KEY",
    "APIFY_TOKEN",
    "TWILIO_ACCOUNT_SID",
    "TWILIO_AUTH_TOKEN",
    "TWILIO_PHONE_NUMBER",
    "SUPABASE_URL",
    "SUPABASE_SERVICE_ROLE_KEY",
    "ADMIN_API_KEY",
]


@pytest.fixture(autouse=True, scope="session")
def _hermetic_test_env():
    """Ensure tests never read the developer's .env and never leak real secrets.

    (1) Removes all provider settings env vars so .env values cannot leak in.
    (2) Forces Settings to ignore the .env file by clearing model_config env_file.
    (3) Clears the cached get_settings() so new Settings() calls use test values.
    """
    orig_env = {k: os.environ.get(k) for k in _SENSITIVE_ENV_VARS}
    for k in _SENSITIVE_ENV_VARS:
        os.environ.pop(k, None)
    os.environ["DEMO_MODE"] = "false"
    os.environ["ENVIRONMENT"] = "testing"

    # Force Settings to ignore .env file
    orig_model_config = dict(Settings.model_config)
    Settings.model_config = {
        **orig_model_config,
        "env_file": None,
    }

    # Clear cached get_settings()
    get_settings.cache_clear()

    yield

    # Restore original env
    for k, v in orig_env.items():
        if v is None:
            os.environ.pop(k, None)
        else:
            os.environ[k] = v

    Settings.model_config = orig_model_config
    get_settings.cache_clear()


def test_no_real_secrets_in_test_env():
    """Fail if any sensitive env var is set to a non-test (non-placeholder) value during tests."""

    for key in _SENSITIVE_ENV_VARS:
        val = os.environ.get(key)
        if val is not None:
            assert _is_placeholder(val), (
                f"{key} is set to a non-test value ('{val[:3]}...' len={len(val)}) "
                f"in the test environment — tests must not use real secrets"
            )


# ---------------------------------------------------------------------------
# FakeLLM & FakeSearch fixtures
# ---------------------------------------------------------------------------


class _FakeCompletions:
    def __init__(self, handler: Callable[[Dict[str, Any]], Any], calls: List[Dict[str, Any]]):
        self._handler = handler
        self._calls = calls

    async def create(self, **kwargs):
        self._calls.append(kwargs)
        result = self._handler(kwargs)
        if isinstance(result, Exception):
            raise result
        if isinstance(result, str):
            return SimpleNamespace(
                choices=[SimpleNamespace(message=SimpleNamespace(content=result))],
                usage=SimpleNamespace(prompt_tokens=10, completion_tokens=15, total_tokens=25),
            )
        return result


class FakeLLMClient:
    """In-memory fake matching the AsyncOpenAI interface used by llm_client."""

    def __init__(self, responses: Optional[List[Any]] = None):
        self.calls: List[Dict[str, Any]] = []
        self._queue: List[Any] = list(responses or [])
        self._custom_handler: Optional[Callable[[Dict[str, Any]], Any]] = None
        self.chat = SimpleNamespace(completions=_FakeCompletions(self._dispatch, self.calls))

    def set_handler(self, fn: Callable[[Dict[str, Any]], Any]) -> None:
        self._custom_handler = fn

    def _dispatch(self, kwargs: Dict[str, Any]) -> Any:
        if self._custom_handler is not None:
            return self._custom_handler(kwargs)
        if not self._queue:
            raise AssertionError(f"FakeLLMClient queue exhausted after {len(self.calls)} calls")
        return self._queue.pop(0)

    async def close(self) -> None:
        return None


class FakeSearchProvider(SearchProvider):
    """In-memory fake search provider implementing `SearchProvider`."""

    name = "tavily"

    def __init__(
        self,
        results_by_query: Optional[Dict[str, List[SearchResult]]] = None,
        default_results: Optional[List[SearchResult]] = None,
        error: Optional[Exception] = None,
        name: str = "tavily",
    ):
        self.name = name
        self.results_by_query = results_by_query or {}
        self.default_results = default_results or []
        self.error = error
        self.queries: List[str] = []

    async def search(self, query: str, max_results: Optional[int] = None) -> List[SearchResult]:
        self.queries.append(query)
        if self.error is not None:
            raise self.error
        items = self.results_by_query.get(query, self.default_results)
        return dedupe_and_normalize_results(list(items), max_results=max_results)


@pytest.fixture
def fake_llm_factory():
    def _make(responses: Optional[List[Any]] = None) -> FakeLLMClient:
        return FakeLLMClient(responses)

    return _make


@pytest.fixture
def fake_search_factory():
    def _make(
        results_by_query: Optional[Dict[str, List[SearchResult]]] = None,
        default_results: Optional[List[SearchResult]] = None,
        error: Optional[Exception] = None,
        name: str = "tavily",
    ) -> FakeSearchProvider:
        return FakeSearchProvider(
            results_by_query=results_by_query,
            default_results=default_results,
            error=error,
            name=name,
        )

    return _make


# ---------------------------------------------------------------------------
# LLM client state isolation
# ---------------------------------------------------------------------------


@pytest.fixture(autouse=True)
def _reset_llm_state():
    """Reset mutable LLM client state after every test.

    Prevents a 429 cooldown or cached schema downgrade set by one test from
    leaking into another test.
    """
    yield
    from backend.services.llm_client import reset_llm_state

    reset_llm_state()
