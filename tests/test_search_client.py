"""Hermetic tests for `backend.services.search_client`."""

from __future__ import annotations

import httpx
import pytest

from backend.services import search_client
from backend.services.search_client import (
    SearchResult,
    SearchUnavailable,
    TavilySearchProvider,
    dedupe_and_normalize_results,
)


def test_dedupe_drop_empty_and_truncate():
    """dedupe_and_normalize_results drops empty snippets, truncates ~800 chars, and dedupes URLs."""
    long_snippet = "A" * 1000
    items = [
        SearchResult(title="Empty", url="https://empty.example/1", snippet="   "),
        SearchResult(title="First", url="https://Example.com/article/#sec", snippet=long_snippet),
        SearchResult(
            title="Duplicate", url="https://example.com/article", snippet="duplicate body"
        ),
        SearchResult(
            title="Second",
            url="https://www.reuters.com/world/item",
            snippet="Valid fact check snippet",
        ),
    ]
    cleaned = dedupe_and_normalize_results(items)
    assert len(cleaned) == 2
    assert cleaned[0].id == 1
    assert len(cleaned[0].snippet) <= 800
    assert cleaned[0].domain == "example.com"
    assert cleaned[1].id == 2
    assert cleaned[1].domain == "reuters.com"


@pytest.mark.asyncio
async def test_tavily_payload_parsing_and_dedupe(monkeypatch):
    """TavilySearchProvider parses JSON payload, dedupes URLs, and extracts domains."""
    payload = {
        "results": [
            {
                "title": "Fact Check 1",
                "url": "https://www.snopes.com/fact-check/abc/",
                "content": "Verified false claim details.",
                "published_date": "2026-01-01",
            },
            {
                "title": "Duplicate",
                "url": "https://www.snopes.com/fact-check/abc",
                "content": "Duplicate should be dropped.",
            },
            {
                "title": "Empty",
                "url": "https://empty.org/a",
                "content": "",
            },
        ]
    }

    class FakeAsyncClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def post(self, url, json=None):
            req = httpx.Request("POST", url)
            return httpx.Response(200, json=payload, request=req)

    monkeypatch.setattr(search_client.httpx, "AsyncClient", FakeAsyncClient)

    provider = TavilySearchProvider(api_key="tvly-fake12345678901234567890")
    results = await provider.search("test claim", max_results=5)
    assert len(results) == 1
    assert results[0].id == 1
    assert results[0].domain == "snopes.com"
    assert results[0].published == "2026-01-01"


@pytest.mark.asyncio
async def test_tavily_timeout_raises_search_unavailable(monkeypatch):
    """TavilySearchProvider raises SearchUnavailable on timeout."""

    class TimeoutAsyncClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def post(self, url, json=None):
            raise httpx.ReadTimeout("timed out")

    monkeypatch.setattr(search_client.httpx, "AsyncClient", TimeoutAsyncClient)

    provider = TavilySearchProvider(api_key="tvly-fake12345678901234567890")
    with pytest.raises(SearchUnavailable):
        await provider.search("test claim")
