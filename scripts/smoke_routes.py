"""Strict smoke test: verify all routes on the ROOT FastAPI app under four configs.

Uses FastAPI TestClient (no live server process needed).

Configurations tested:
  (1) config-1-no-keys-no-demo   : No LLM key, DEMO_MODE=false
      -> LLM routes MUST return 503 (llm_not_configured), /api/readyz -> 503
  (2) config-2-no-keys-demo      : No LLM key, DEMO_MODE=true
      -> ALL routes MUST return 200; demo LLM routes include "demo": true
  (3) config-3a-dummy-key-401    : Hermetic (socket-guarded + mocked network layer)
      -> Simulated provider 401 MUST map to 503 (llm_auth_failed)
  (4) config-3b-dummy-key-timeout: Hermetic (socket-guarded + mocked network layer)
      -> Simulated provider timeout MUST map to 504 (llm_timeout)

Any route status outside its explicitly expected set FAILS the run (non-zero exit).
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Dict, List, Set, Tuple

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402
from main import app  # noqa: E402

# Endpoints to smoke-test: (method, path, optional json body)
TEST_CASES: List[Tuple[str, str, dict | None]] = [
    ("GET", "/", None),
    ("GET", "/dashboard", None),
    ("GET", "/agents", None),
    ("GET", "/about", None),
    ("GET", "/submit", None),
    ("GET", "/api/healthz", None),
    ("GET", "/api/dashboard/claims", None),
    ("GET", "/api/docs", None),
    ("GET", "/api/openapi.json", None),
    ("GET", "/api/readyz", None),
    ("POST", "/api/explain-claim", {"claim": "Test claim", "verdict": "False"}),
    ("POST", "/api/claims/submit", {"claim_text": "The moon is made of green cheese"}),
    ("POST", "/api/trending/scan", {"asset_name": "Test"}),
    ("POST", "/api/defense/generate", {"rumor_text": "Test rumor"}),
    ("GET", "/api/trending-news", None),
    ("POST", "/api/personal/scan", {"name": "Test VIP"}),
    ("GET", "/api/war-room/signals", None),
    ("GET", "/api/feed/live", None),
]

SYNC_LLM_ROUTES: Set[Tuple[str, str]] = {
    ("POST", "/api/explain-claim"),
    ("POST", "/api/trending/scan"),
    ("POST", "/api/defense/generate"),
    ("POST", "/api/personal/scan"),
}

ALL_LLM_ROUTES: Set[Tuple[str, str]] = SYNC_LLM_ROUTES | {("POST", "/api/claims/submit")}


def expected_statuses_for_config(config_name: str) -> Dict[Tuple[str, str], Set[int]]:
    """Return explicit expected HTTP status code set for every (method, path) per config."""
    expected: Dict[Tuple[str, str], Set[int]] = {}
    for method, path, _ in TEST_CASES:
        key = (method, path)
        if config_name == "config-1-no-keys-no-demo":
            if key in ALL_LLM_ROUTES or key == ("GET", "/api/readyz"):
                expected[key] = {503}
            else:
                expected[key] = {200}
        elif config_name == "config-2-no-keys-demo":
            expected[key] = {200}
        elif config_name == "config-3a-dummy-key-401":
            if key in SYNC_LLM_ROUTES:
                expected[key] = {503}
            else:
                expected[key] = {200}
        elif config_name == "config-3b-dummy-key-timeout":
            if key in SYNC_LLM_ROUTES:
                expected[key] = {504}
            else:
                expected[key] = {200}
        else:
            raise ValueError(f"Unknown smoke config: {config_name}")
    return expected


def install_socket_guard() -> None:
    """Block all external TCP sockets (allow loopback for TestClient / asyncio)."""
    import socket

    orig_connect = socket.socket.connect
    orig_create_connection = socket.create_connection

    def _is_loopback(address) -> bool:
        if isinstance(address, tuple) and address:
            return str(address[0]) in ("127.0.0.1", "::1", "localhost", "")
        return False

    def _guarded_connect(self, address):
        if getattr(self, "family", None) == getattr(socket, "AF_UNIX", -1) or _is_loopback(address):
            return orig_connect(self, address)
        raise RuntimeError(f"External network blocked in hermetic smoke config: {address!r}")

    def _guarded_create_connection(address, *args, **kwargs):
        if _is_loopback(address):
            return orig_create_connection(address, *args, **kwargs)
        raise RuntimeError(f"External network blocked in hermetic smoke config: {address!r}")

    socket.socket.connect = _guarded_connect  # type: ignore[method-assign]
    socket.create_connection = _guarded_create_connection  # type: ignore[assignment]


def install_feed_stubs() -> None:
    """Stub non-LLM external web/RSS/Apify feed calls so smoke tests never touch the network."""
    from backend.agents.personal_agent import PersonalWatchAgent
    from backend.agents.trending_agent import TrendingAgent

    TrendingAgent.fetch_news = lambda self, kw, limit=5: [  # type: ignore[method-assign]
        {
            "title": f"Headline about {kw}",
            "link": "https://news.example/1",
            "published": "2026-01-01T00:00:00Z",
            "source": "Example",
        }
    ]
    PersonalWatchAgent.search_web_mentions = lambda self, vip, max_results=10: [  # type: ignore[method-assign]
        {
            "source": "Web",
            "title": f"Mention of {vip}",
            "url": "https://web.example/1",
            "snippet": "Sample",
            "content": "Sample",
        }
    ]
    PersonalWatchAgent.search_social_mentions = (  # type: ignore[method-assign]
        lambda self, vip, official_handle=None, max_results=10: ([], "skipped: hermetic mock")
    )


def install_hermetic_mocks(mode: str) -> None:
    """Monkeypatch LLM/search/feed network layers for hermetic Config 3 runs."""
    import httpx
    from types import SimpleNamespace
    from openai import APITimeoutError, AuthenticationError
    from backend.services import llm_client, search_client

    install_feed_stubs()

    class _MockSearch(search_client.SearchProvider):
        name = "tavily"

        async def search(self, query: str, max_results=None):
            return [
                search_client.SearchResult(
                    id=1,
                    title="Mock Result",
                    url="https://mock.example/1",
                    snippet="Mock grounding snippet.",
                    domain="mock.example",
                )
            ]

    search_client.get_search_provider = lambda: _MockSearch()  # type: ignore[assignment]
    from backend.agents import research_agent as ra_mod

    ra_mod.get_search_provider = lambda: _MockSearch()

    class _FailingCompletions:
        async def create(self, **kwargs):
            req = httpx.Request("POST", "https://api.groq.com/openai/v1/chat/completions")
            if mode == "401":
                resp = httpx.Response(401, request=req)
                raise AuthenticationError("Invalid API key", response=resp, body=None)
            raise APITimeoutError(request=req)

    class _FailingClient:
        def __init__(self):
            self.chat = SimpleNamespace(completions=_FailingCompletions())

        async def close(self):
            return None

    llm_client.make_async_client = lambda timeout=None: _FailingClient()  # type: ignore[assignment]


def run_and_validate(config_name: str, test_client: TestClient) -> Tuple[list, list]:
    """Run all TEST_CASES and strictly validate status codes and payload contracts."""
    expected_map = expected_statuses_for_config(config_name)
    results = []
    errors: List[str] = []

    for method, path, body in TEST_CASES:
        try:
            resp = test_client.get(path) if method == "GET" else test_client.post(path, json=body)
            status = resp.status_code
            try:
                parsed = resp.json()
                preview = json.dumps(parsed)[:200]
            except Exception:
                parsed = None
                preview = resp.text[:200]

            results.append((method, path, status, preview))
            allowed = expected_map[(method, path)]
            ok = status in allowed
            flag = "OK" if ok else "FAIL"
            print(
                f"  [{config_name}] {flag:4s} {method:4s} {path:30s} {status} (expected {sorted(allowed)})"
            )

            if not ok:
                errors.append(
                    f"[{config_name}] {method} {path} returned {status}, expected {sorted(allowed)}: {preview}"
                )
                continue

            # Contract assertions per config
            if config_name == "config-1-no-keys-no-demo" and (method, path) in ALL_LLM_ROUTES:
                code = (parsed or {}).get("detail", {}).get("code")
                if code != "llm_not_configured":
                    errors.append(
                        f"[{config_name}] {method} {path} detail.code={code!r}, expected 'llm_not_configured'"
                    )
            elif config_name == "config-2-no-keys-demo":
                if path == "/api/readyz" and not (parsed or {}).get("demo_mode"):
                    errors.append(f"[{config_name}] GET /api/readyz demo_mode is not True")
                if (method, path) in ALL_LLM_ROUTES and not (parsed or {}).get("demo"):
                    errors.append(
                        f"[{config_name}] {method} {path} missing 'demo': true in response"
                    )
            elif config_name == "config-3a-dummy-key-401" and (method, path) in SYNC_LLM_ROUTES:
                code = (parsed or {}).get("detail", {}).get("code")
                if code != "llm_auth_failed":
                    errors.append(
                        f"[{config_name}] {method} {path} detail.code={code!r}, expected 'llm_auth_failed'"
                    )
            elif config_name == "config-3b-dummy-key-timeout" and (method, path) in SYNC_LLM_ROUTES:
                code = (parsed or {}).get("detail", {}).get("code")
                if code != "llm_timeout":
                    errors.append(
                        f"[{config_name}] {method} {path} detail.code={code!r}, expected 'llm_timeout'"
                    )

        except Exception as exc:
            results.append((method, path, "EXCEPTION", str(exc)[:200]))
            errors.append(f"[{config_name}] {method} {path} raised exception: {exc}")

    return results, errors


def check_route_table() -> list[str]:
    """Check route table invariants. Returns list of error messages."""
    errors = []
    all_routes = [r.path for r in app.routes if hasattr(r, "path")]

    double_api = [p for p in all_routes if "/api/api" in p]
    if double_api:
        errors.append(f"DOUBLE-PREFIX ROUTES FOUND: {double_api}")
    else:
        print("PASS: No route path contains /api/api")

    seen = set()
    dupes = []
    for route in app.routes:
        if hasattr(route, "path") and hasattr(route, "methods"):
            for m in route.methods:
                pair = (m, route.path)
                if pair in seen:
                    dupes.append(pair)
                seen.add(pair)

    if dupes:
        errors.append(f"DUPLICATE ROUTES FOUND: {dupes}")
    else:
        print("PASS: No duplicate method+path routes")

    tc = TestClient(app)
    for test_path in ("/api/api/healthz", "/api/api/trending/scan", "/api/api/dashboard/claims"):
        resp = tc.get(test_path)
        if resp.status_code != 404:
            errors.append(f"GET {test_path} returned {resp.status_code}, expected 404")
        else:
            print(f"PASS: GET {test_path} -> 404")

    return errors


def run_config(config_name: str, env_overrides: dict) -> dict:
    """Run one smoke configuration in an isolated subprocess."""
    env = os.environ.copy()
    for k in (
        "LLM_API_KEY",
        "LLM_BASE_URL",
        "LLM_MODEL",
        "LLM_FALLBACK_MODEL",
        "LLM_MAX_RETRIES",
        "DEMO_MODE",
        "TAVILY_API_KEY",
        "SEARCH_PROVIDER",
        "APIFY_TOKEN",
        "SUPABASE_URL",
        "SUPABASE_SERVICE_ROLE_KEY",
        "TWILIO_ACCOUNT_SID",
        "TWILIO_AUTH_TOKEN",
        "TWILIO_PHONE_NUMBER",
        "ADMIN_API_KEY",
    ):
        env.pop(k, None)
    env.update(env_overrides)

    hermetic_setup = "install_socket_guard()\ninstall_feed_stubs()"
    if config_name == "config-3a-dummy-key-401":
        hermetic_setup = 'install_socket_guard()\ninstall_hermetic_mocks("401")'
    elif config_name == "config-3b-dummy-key-timeout":
        hermetic_setup = 'install_socket_guard()\ninstall_hermetic_mocks("timeout")'

    runner_code = f'''
import sys
sys.path.insert(0, r"{Path(__file__).resolve().parent.parent}")
from backend.config import Settings, get_settings
Settings.model_config = {{**Settings.model_config, "env_file": None}}
get_settings.cache_clear()
from fastapi.testclient import TestClient
from main import app
from smoke_routes import run_and_validate, check_route_table, install_socket_guard, install_feed_stubs, install_hermetic_mocks

{hermetic_setup}
client = TestClient(app)
_, errors = run_and_validate("{config_name}", client)
errors += check_route_table()

if errors:
    print("ERRORS:")
    for e in errors:
        print(f"  - {{e}}")
    sys.exit(1)
print("ALL CHECKS PASSED for {config_name}")
sys.exit(0)
'''
    runner_path = Path(__file__).parent / "_smoke_runner.py"
    runner_path.write_text(runner_code, encoding="utf-8")
    try:
        proc = subprocess.run(
            [sys.executable, str(runner_path)],
            env=env,
            capture_output=True,
            text=True,
            timeout=180,
        )
    finally:
        try:
            runner_path.unlink()
        except Exception:
            pass

    return {
        "config": config_name,
        "returncode": proc.returncode,
        "stdout": proc.stdout,
        "stderr": proc.stderr,
    }


if __name__ == "__main__":
    all_errors = []

    print("=" * 70)
    print("ROUTE TABLE INVARIANTS (in-process)")
    print("=" * 70)
    all_errors += check_route_table()

    configs = [
        ("config-1-no-keys-no-demo", {"DEMO_MODE": "false"}),
        ("config-2-no-keys-demo", {"DEMO_MODE": "true"}),
        (
            "config-3a-dummy-key-401",
            {"LLM_API_KEY": "gsk_dummykey1234567890abcdef", "LLM_MAX_RETRIES": "0"},
        ),
        (
            "config-3b-dummy-key-timeout",
            {"LLM_API_KEY": "gsk_dummykey1234567890abcdef", "LLM_MAX_RETRIES": "0"},
        ),
    ]

    for config_name, env_overrides in configs:
        print("=" * 70)
        print(f"SMOKE TEST: {config_name}")
        print("=" * 70)
        result = run_config(config_name, env_overrides)
        print(result["stdout"])
        if result["returncode"] != 0:
            if result["stderr"]:
                print("STDERR:", result["stderr"][:2000])
            all_errors.append(f"{config_name}: subprocess exited with {result['returncode']}")

    print("=" * 70)
    if all_errors:
        print("SMOKE TEST FAILED:")
        for e in all_errors:
            print(f"  - {e}")
        sys.exit(1)
    print("SMOKE TEST PASSED: all configs satisfied")
    sys.exit(0)
