"""Shared test fixtures and hermetic network-blocking guard."""

from __future__ import annotations

import socket
from types import SimpleNamespace
from typing import Any, Callable, Dict, List, Optional

import pytest

from backend.services.search_client import SearchProvider, SearchResult, dedupe_and_normalize_results


# ---------------------------------------------------------------------------
# Hermetic network guard (forbids all external network connections in tests)
# ---------------------------------------------------------------------------

@pytest.fixture(autouse=True)
def _block_external_network(monkeypatch):
    """Fail any test that attempts to open an external TCP connection."""
    orig_connect = socket.socket.connect
    orig_create_connection = socket.create_connection

    def _is_loopback(address) -> bool:
        if isinstance(address, tuple) and address:
            host = str(address[0])
            return host in ("127.0.0.1", "::1", "localhost", "")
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

    monkeypatch.setattr(socket.socket, "connect", _guarded_connect)
    monkeypatch.setattr(socket, "create_connection", _guarded_create_connection)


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
        self.chat = SimpleNamespace(
            completions=_FakeCompletions(self._dispatch, self.calls)
        )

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

    async def search(
        self, query: str, max_results: Optional[int] = None
    ) -> List[SearchResult]:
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
