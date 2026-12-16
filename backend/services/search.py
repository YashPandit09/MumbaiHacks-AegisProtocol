"""Search provider abstraction.

Supported providers:
  - ``tavily``   — Tavily Search API (requires TAVILY_API_KEY)
  - ``duckduckgo`` — DuckDuckGo HTML search (no key, best-effort/unofficial)
  - ``none``     — no search, returns empty results

Configuration:
  - SEARCH_PROVIDER: "tavily" | "duckduckgo" | "none" (default: "tavily")
  - TAVILY_API_KEY: required for the tavily provider

If SEARCH_PROVIDER=tavily but no key is configured, the system automatically
falls back to duckduckgo and logs a one-time warning. The effective provider
is exposed via settings.effective_search_provider.
"""

import logging
from typing import List, Dict, Optional

from backend.config import get_settings, _is_placeholder

settings = get_settings()
logger = logging.getLogger(__name__)

# One-time warning flag for tavily→duckduckgo fallback
_tavily_fallback_warned = False


def _log_tavily_fallback() -> None:
    """Log a one-time warning when falling back from Tavily to DuckDuckGo."""
    global _tavily_fallback_warned
    if not _tavily_fallback_warned:
        logger.warning(
            "SEARCH_PROVIDER=tavily but TAVILY_API_KEY is not configured. "
            "Falling back to DuckDuckGo search (unofficial, rate-limited). "
            "Set TAVILY_API_KEY for reliable search."
        )
        _tavily_fallback_warned = True


class SearchResult:
    """A single search result."""

    def __init__(self, title: str, url: str, content: str, source: str):
        self.title = title
        self.url = url
        self.content = content
        self.source = source

    def to_dict(self) -> Dict[str, str]:
        return {
            "title": self.title,
            "url": self.url,
            "content": self.content,
            "source": self.source,
        }


class SearchProvider:
    """Abstract base for search providers."""

    name: str = "base"

    def search(self, query: str, max_results: int = 5) -> List[SearchResult]:
        raise NotImplementedError


class TavilySearchProvider(SearchProvider):
    """Tavily Search API provider."""

    name = "tavily"

    def __init__(self, api_key: str):
        self.api_key = api_key

    def search(self, query: str, max_results: int = 5) -> List[SearchResult]:
        import requests

        try:
            resp = requests.post(
                "https://api.tavily.com/search",
                json={
                    "api_key": self.api_key,
                    "query": query,
                    "max_results": max_results,
                    "search_depth": "basic",
                },
                timeout=15,
            )
            resp.raise_for_status()
            data = resp.json()
        except Exception as exc:
            logger.error(f"Tavily search failed: {exc}")
            return []

        results: List[SearchResult] = []
        for item in data.get("results", []):
            results.append(
                SearchResult(
                    title=item.get("title", ""),
                    url=item.get("url", ""),
                    content=item.get("content", ""),
                    source="tavily",
                )
            )
        return results


class DuckDuckGoSearchProvider(SearchProvider):
    """DuckDuckGo HTML search provider (no API key, unofficial/best-effort)."""

    name = "duckduckgo"

    def search(self, query: str, max_results: int = 5) -> List[SearchResult]:
        from duckduckgo_search import DDGS

        results: List[SearchResult] = []
        try:
            with DDGS() as ddgs:
                for r in ddgs.text(query, max_results=max_results):
                    results.append(
                        SearchResult(
                            title=r.get("title", ""),
                            url=r.get("href", ""),
                            content=r.get("body", ""),
                            source="duckduckgo",
                        )
                    )
        except Exception as exc:
            logger.error(f"DuckDuckGo search failed: {exc}")
        return results


class NoneSearchProvider(SearchProvider):
    """No search provider — always returns empty results."""

    name = "none"

    def search(self, query: str, max_results: int = 5) -> List[SearchResult]:
        return []


def get_search_provider() -> SearchProvider:
    """Return the configured search provider.

    If SEARCH_PROVIDER=tavily but no key is set, falls back to duckduckgo
    with a one-time warning.
    """
    provider_name = settings.effective_search_provider

    if provider_name == "tavily" and settings.has_tavily:
        return TavilySearchProvider(settings.TAVILY_API_KEY.get_secret_value())

    if provider_name == "tavily" and not settings.has_tavily:
        _log_tavily_fallback()
        return DuckDuckGoSearchProvider()

    if provider_name == "duckduckgo":
        return DuckDuckGoSearchProvider()

    # "none" or anything else
    return NoneSearchProvider()
