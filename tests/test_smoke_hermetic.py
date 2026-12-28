"""Hermetic pytest versions of the strict route smoke tests (all 4 configs)."""

from __future__ import annotations

from fastapi.testclient import TestClient

from backend.agents.personal_agent import PersonalWatchAgent
from backend.agents.trending_agent import TrendingAgent
from backend.config import Settings, get_settings
from backend.db import database as db_mod
from backend.routers import agents as agents_router
from backend.routers import claims as claims_router
from backend.routers import dashboard as dashboard_router
from backend.routers import health as health_router
from backend.services import intelligence as intel_mod
from backend.services import llm_client, search_client
from main import app
from scripts.smoke_routes import run_and_validate


def _patch_all_settings(monkeypatch, settings_obj: Settings) -> None:
    monkeypatch.setattr(llm_client, "get_settings", lambda: settings_obj)
    monkeypatch.setattr(search_client, "get_settings", lambda: settings_obj)
    monkeypatch.setattr(agents_router, "get_settings", lambda: settings_obj)
    monkeypatch.setattr(claims_router, "get_settings", lambda: settings_obj)
    monkeypatch.setattr(dashboard_router, "get_settings", lambda: settings_obj)
    monkeypatch.setattr(health_router, "get_settings", lambda: settings_obj)
    monkeypatch.setattr(intel_mod, "get_settings", lambda: settings_obj)
    monkeypatch.setattr(db_mod, "get_settings", lambda: settings_obj)
    get_settings.cache_clear()
    db_mod.get_supabase_client.cache_clear()
    from backend import main as backend_main
    from backend.agents import research_agent as ra_mod

    backend_main.reset_rate_limiter()
    monkeypatch.setattr(backend_main, "get_settings", lambda: settings_obj)
    monkeypatch.setattr(ra_mod, "get_settings", lambda: settings_obj)
    if dashboard_router._research_agent is not None:
        dashboard_router._research_agent = ra_mod.ResearchAgent()


def _stub_external_feeds(monkeypatch) -> None:
    monkeypatch.setattr(
        TrendingAgent,
        "fetch_news",
        lambda self, kw, limit=5: [
            {
                "title": f"News for {kw}",
                "link": "https://news.example/1",
                "published": "2026-01-01T00:00:00Z",
                "source": "Example",
            }
        ],
    )
    monkeypatch.setattr(
        PersonalWatchAgent,
        "search_web_mentions",
        lambda self, vip, max_results=10: [
            {
                "source": "Web",
                "title": f"Mention of {vip}",
                "url": "https://web.example/1",
                "snippet": "Sample",
                "content": "Sample",
            }
        ],
    )
    monkeypatch.setattr(
        PersonalWatchAgent,
        "search_social_mentions",
        lambda self, vip, official_handle=None, max_results=10: ([], "skipped: hermetic test"),
    )
    from backend.agents import personal_agent as pa_mod

    monkeypatch.setattr(pa_mod.personal_watch_agent, "apify_client", None)


def test_smoke_config1_no_keys_no_demo(monkeypatch):
    _stub_external_feeds(monkeypatch)
    _patch_all_settings(monkeypatch, Settings(_env_file=None, LLM_API_KEY=None, DEMO_MODE=False))
    client = TestClient(app)
    _, errors = run_and_validate("config-1-no-keys-no-demo", client)
    assert errors == []


def test_smoke_config2_demo_mode(monkeypatch):
    _stub_external_feeds(monkeypatch)
    _patch_all_settings(monkeypatch, Settings(_env_file=None, LLM_API_KEY=None, DEMO_MODE=True))
    client = TestClient(app)
    _, errors = run_and_validate("config-2-no-keys-demo", client)
    assert errors == []


def test_smoke_config3a_dummy_key_401_hermetic(monkeypatch):
    import httpx
    from types import SimpleNamespace
    from openai import AuthenticationError

    _stub_external_feeds(monkeypatch)
    _patch_all_settings(
        monkeypatch,
        Settings(
            _env_file=None,
            LLM_API_KEY="gsk_dummykey1234567890abcdef",
            LLM_MAX_RETRIES=0,
            DEMO_MODE=False,
        ),
    )

    class _MockSearch(search_client.SearchProvider):
        name = "tavily"

        async def search(self, query: str, max_results=None):
            return [
                search_client.SearchResult(
                    id=1,
                    title="Mock",
                    url="https://mock.example/1",
                    snippet="Mock",
                    domain="mock.example",
                )
            ]

    from backend.agents import research_agent as ra_mod

    monkeypatch.setattr(ra_mod, "get_search_provider", lambda: _MockSearch())

    class _Completions401:
        async def create(self, **kwargs):
            req = httpx.Request("POST", "https://api.groq.com/openai/v1/chat/completions")
            raise AuthenticationError(
                "Invalid key", response=httpx.Response(401, request=req), body=None
            )

    monkeypatch.setattr(
        llm_client,
        "make_async_client",
        lambda timeout=None: SimpleNamespace(
            chat=SimpleNamespace(completions=_Completions401()),
            close=lambda: None,
        ),
    )

    # Async close helper
    async def _noop():
        return None

    monkeypatch.setattr(
        llm_client,
        "make_async_client",
        lambda timeout=None: SimpleNamespace(
            chat=SimpleNamespace(completions=_Completions401()),
            close=_noop,
        ),
    )

    client = TestClient(app)
    _, errors = run_and_validate("config-3a-dummy-key-401", client)
    assert errors == []


def test_smoke_config3b_dummy_key_timeout_hermetic(monkeypatch):
    import httpx
    from types import SimpleNamespace
    from openai import APITimeoutError

    _stub_external_feeds(monkeypatch)
    _patch_all_settings(
        monkeypatch,
        Settings(
            _env_file=None,
            LLM_API_KEY="gsk_dummykey1234567890abcdef",
            LLM_MAX_RETRIES=0,
            DEMO_MODE=False,
        ),
    )

    class _MockSearch(search_client.SearchProvider):
        name = "tavily"

        async def search(self, query: str, max_results=None):
            return [
                search_client.SearchResult(
                    id=1,
                    title="Mock",
                    url="https://mock.example/1",
                    snippet="Mock",
                    domain="mock.example",
                )
            ]

    from backend.agents import research_agent as ra_mod

    monkeypatch.setattr(ra_mod, "get_search_provider", lambda: _MockSearch())

    class _CompletionsTimeout:
        async def create(self, **kwargs):
            req = httpx.Request("POST", "https://api.groq.com/openai/v1/chat/completions")
            raise APITimeoutError(request=req)

    async def _noop():
        return None

    monkeypatch.setattr(
        llm_client,
        "make_async_client",
        lambda timeout=None: SimpleNamespace(
            chat=SimpleNamespace(completions=_CompletionsTimeout()),
            close=_noop,
        ),
    )

    client = TestClient(app)
    _, errors = run_and_validate("config-3b-dummy-key-timeout", client)
    assert errors == []
