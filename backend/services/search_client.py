"""Unified async search client abstraction.

Supported providers:
  - ``tavily``     — Tavily Search API (requires TAVILY_API_KEY via settings)
  - ``duckduckgo`` — DuckDuckGo search (no API key; unofficial / best-effort,
                     rate limits or blocks possible — intended for development)
  - ``none``       — search disabled; returns empty results (ungrounded)

If SEARCH_PROVIDER=tavily but TAVILY_API_KEY is missing/placeholder, the client
automatically falls back to DuckDuckGo and logs a one-time warning.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Dict, List, Optional
from urllib.parse import urlparse, urlunparse

import httpx
from pydantic import BaseModel

from backend.config import get_settings

logger = logging.getLogger(__name__)

MAX_SNIPPET_CHARS = 800
SEARCH_TIMEOUT_SECONDS = 15.0

_tavily_fallback_warned = False


class SearchUnavailable(Exception):
    """Raised when the configured search provider fails or times out."""


class SearchResult(BaseModel):
    """Normalized web search result."""

    id: int = 0
    title: str = ""
    url: str
    snippet: str
    published: Optional[str] = None
    domain: str = ""

    def to_dict(self) -> Dict[str, object]:
        return self.model_dump()


def _log_tavily_fallback() -> None:
    """Log a one-time warning when falling back from Tavily to DuckDuckGo."""
    global _tavily_fallback_warned
    if not _tavily_fallback_warned:
        logger.warning(
            "SEARCH_PROVIDER=tavily but TAVILY_API_KEY is not configured. "
            "Falling back to DuckDuckGo search (unofficial/best-effort, rate limits possible). "
            "Set TAVILY_API_KEY for production search."
        )
        _tavily_fallback_warned = True


def _canonical_url(url: str) -> str:
    """Normalize a URL for deduplication (strip fragment, trailing slash, lowercase host)."""
    raw = (url or "").strip()
    if not raw:
        return ""
    parsed = urlparse(raw)
    scheme = (parsed.scheme or "https").lower()
    netloc = parsed.netloc.lower()
    path = parsed.path.rstrip("/") or "/"
    return urlunparse((scheme, netloc, path, "", parsed.query, ""))


def _extract_domain(url: str) -> str:
    try:
        host = urlparse(url).netloc.lower()
        if host.startswith("www."):
            host = host[4:]
        return host
    except Exception:
        return ""


def _truncate_snippet(text: str, limit: int = MAX_SNIPPET_CHARS) -> str:
    cleaned = " ".join((text or "").split())
    if len(cleaned) <= limit:
        return cleaned
    return cleaned[: limit - 3].rstrip() + "..."


def dedupe_and_normalize_results(
    results: List[SearchResult],
    max_results: Optional[int] = None,
) -> List[SearchResult]:
    """Drop empty snippets, truncate to ~800 chars, dedupe by URL, and assign integer IDs."""
    seen_urls: set[str] = set()
    normalized: List[SearchResult] = []
    for item in results:
        snippet = _truncate_snippet(item.snippet)
        if not snippet:
            continue
        url = (item.url or "").strip()
        if not url:
            continue
        canon = _canonical_url(url)
        if canon in seen_urls:
            continue
        seen_urls.add(canon)
        domain = item.domain or _extract_domain(url)
        normalized.append(
            SearchResult(
                id=len(normalized) + 1,
                title=(item.title or "").strip(),
                url=url,
                snippet=snippet,
                published=item.published,
                domain=domain,
            )
        )
        if max_results is not None and len(normalized) >= max_results:
            break
    return normalized


class SearchProvider:
    """Base interface for async web search providers."""

    name: str = "base"

    async def search(
        self, query: str, max_results: Optional[int] = None
    ) -> List[SearchResult]:
        raise NotImplementedError


class TavilySearchProvider(SearchProvider):
    """Tavily Search API provider (reads API key and params from settings)."""

    name = "tavily"

    def __init__(self, api_key: str, timeout: float = SEARCH_TIMEOUT_SECONDS):
        self.api_key = api_key
        self.timeout = timeout

    async def search(
        self,
        query: str,
        max_results: Optional[int] = None,
        topic: str = "general",
        include_domains: Optional[List[str]] = None,
    ) -> List[SearchResult]:
        settings = get_settings()
        limit = max_results if max_results is not None else settings.SEARCH_MAX_RESULTS
        search_depth = getattr(settings, "TAVILY_SEARCH_DEPTH", "basic")
        try:
            async with httpx.AsyncClient(timeout=self.timeout) as client:
                payload: dict = {
                    "api_key": self.api_key,
                    "query": query,
                    "max_results": limit,
                    "search_depth": search_depth,
                    "topic": topic,
                }
                if include_domains:
                    payload["include_domains"] = include_domains
                resp = await client.post(
                    "https://api.tavily.com/search",
                    json=payload,
                )
                resp.raise_for_status()
                data = resp.json()
        except (httpx.TimeoutException, TimeoutError) as exc:
            raise SearchUnavailable(f"Tavily search timed out: {exc}") from exc
        except httpx.HTTPError as exc:
            raise SearchUnavailable(f"Tavily search HTTP error: {exc}") from exc
        except Exception as exc:
            raise SearchUnavailable(f"Tavily search failed: {exc}") from exc

        raw: List[SearchResult] = []
        for item in data.get("results", []) or []:
            raw.append(
                SearchResult(
                    title=str(item.get("title") or ""),
                    url=str(item.get("url") or ""),
                    snippet=str(item.get("content") or item.get("snippet") or ""),
                    published=item.get("published_date") or item.get("published"),
                    domain=_extract_domain(str(item.get("url") or "")),
                )
            )
        return dedupe_and_normalize_results(raw, max_results=limit)


class DuckDuckGoSearchProvider(SearchProvider):
    """DuckDuckGo search provider (keyless, unofficial/best-effort, dev use)."""

    name = "duckduckgo"

    def __init__(self, timeout: float = SEARCH_TIMEOUT_SECONDS):
        self.timeout = timeout

    def _search_sync(self, query: str, limit: int) -> List[SearchResult]:
        from duckduckgo_search import DDGS

        raw: List[SearchResult] = []
        with DDGS() as ddgs:
            for r in ddgs.text(query, max_results=limit):
                url = str(r.get("href") or r.get("url") or "")
                raw.append(
                    SearchResult(
                        title=str(r.get("title") or ""),
                        url=url,
                        snippet=str(r.get("body") or r.get("snippet") or ""),
                        published=r.get("published"),
                        domain=_extract_domain(url),
                    )
                )
        return dedupe_and_normalize_results(raw, max_results=limit)

    async def search(
        self, query: str, max_results: Optional[int] = None
    ) -> List[SearchResult]:
        settings = get_settings()
        limit = max_results if max_results is not None else settings.SEARCH_MAX_RESULTS
        try:
            return await asyncio.wait_for(
                asyncio.to_thread(self._search_sync, query, limit),
                timeout=self.timeout,
            )
        except (asyncio.TimeoutError, TimeoutError) as exc:
            raise SearchUnavailable(f"DuckDuckGo search timed out: {exc}") from exc
        except Exception as exc:
            raise SearchUnavailable(f"DuckDuckGo search failed: {exc}") from exc


class NoneSearchProvider(SearchProvider):
    """Disabled search provider — always returns empty results."""

    name = "none"

    async def search(
        self, query: str, max_results: Optional[int] = None
    ) -> List[SearchResult]:
        return []


def get_search_provider() -> SearchProvider:
    """Return the active SearchProvider instance from settings."""
    settings = get_settings()
    configured = settings.SEARCH_PROVIDER

    if configured == "tavily":
        if settings.has_tavily:
            return TavilySearchProvider(settings.TAVILY_API_KEY.get_secret_value())
        _log_tavily_fallback()
        return DuckDuckGoSearchProvider()

    if configured == "duckduckgo":
        return DuckDuckGoSearchProvider()

    return NoneSearchProvider()
