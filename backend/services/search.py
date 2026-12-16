"""Backwards-compatible re-export of `backend.services.search_client`."""

from backend.services.search_client import (  # noqa: F401
    DuckDuckGoSearchProvider,
    MAX_SNIPPET_CHARS,
    NoneSearchProvider,
    SEARCH_TIMEOUT_SECONDS,
    SearchProvider,
    SearchResult,
    SearchUnavailable,
    TavilySearchProvider,
    _log_tavily_fallback,
    dedupe_and_normalize_results,
    get_search_provider,
)
