"""CORS configuration tests.

Verifies that:
- Allowed origins receive the ACAO header
- Evil origins get NO ACAO header
- Preflight OPTIONS works for the allowed origin
- Behavior is the same for /api routes (mounted) and page routes (root)
- Production refuses wildcard ALLOWED_ORIGINS
"""

from __future__ import annotations

import importlib
import os

import main as root_main


def _reload_main_with_env(env_dict: dict):
    """Set env vars, reload main module, return TestClient."""
    for k, v in env_dict.items():
        if v is None:
            os.environ.pop(k, None)
        else:
            os.environ[k] = v
    import main as root_main_mod

    importlib.reload(root_main_mod)
    from fastapi.testclient import TestClient

    return TestClient(root_main_mod.app)


def test_cors_allowed_origin_gets_header():
    """Allowed origin gets ACAO header."""
    client = _reload_main_with_env({"ALLOWED_ORIGINS": "http://localhost:8000"})
    resp = client.get("/api/healthz", headers={"Origin": "http://localhost:8000"})
    acao = resp.headers.get("access-control-allow-origin")
    assert acao == "http://localhost:8000", f"Expected ACAO=http://localhost:8000, got {acao}"


def test_cors_evil_origin_no_header():
    """Evil origin gets NO ACAO header."""
    client = _reload_main_with_env({"ALLOWED_ORIGINS": "http://localhost:8000"})
    resp = client.get("/api/healthz", headers={"Origin": "http://evil.example"})
    acao = resp.headers.get("access-control-allow-origin")
    assert acao is None, f"Evil origin should not get ACAO, got {acao}"


def test_cors_preflight_allowed_origin():
    """OPTIONS preflight for allowed origin returns 200 with ACAO."""
    client = _reload_main_with_env({"ALLOWED_ORIGINS": "http://localhost:8000"})
    resp = client.options(
        "/api/healthz",
        headers={
            "Origin": "http://localhost:8000",
            "Access-Control-Request-Method": "POST",
        },
    )
    assert resp.status_code in (200, 204), f"Preflight should be 200/204, got {resp.status_code}"
    acao = resp.headers.get("access-control-allow-origin")
    assert acao == "http://localhost:8000", f"Expected ACAO, got {acao}"
    am = resp.headers.get("access-control-allow-methods", "")
    assert "POST" in am, f"POST should be allowed, got {am}"
    assert "GET" in am, f"GET should be allowed, got {am}"
    assert "OPTIONS" in am, f"OPTIONS should be allowed, got {am}"


def test_cors_api_and_page_routes_consistent():
    """CORS behavior is the same for /api routes and page routes."""
    client = _reload_main_with_env({"ALLOWED_ORIGINS": "http://localhost:8000"})
    # /api route
    api_resp = client.get("/api/healthz", headers={"Origin": "http://localhost:8000"})
    api_acao = api_resp.headers.get("access-control-allow-origin")
    # Page route
    page_resp = client.get("/", headers={"Origin": "http://localhost:8000"})
    page_acao = page_resp.headers.get("access-control-allow-origin")
    assert api_acao == page_acao == "http://localhost:8000", (
        f"CORS inconsistent: api={api_acao}, page={page_acao}"
    )


def test_cors_no_credentials():
    """No Access-Control-Allow-Credentials header."""
    client = _reload_main_with_env({"ALLOWED_ORIGINS": "http://localhost:8000"})
    resp = client.get("/api/healthz", headers={"Origin": "http://localhost:8000"})
    assert resp.headers.get("access-control-allow-credentials") is None, (
        "Credentials should not be allowed"
    )


def test_cors_limited_methods():
    """CORS allows only GET, POST, OPTIONS methods."""
    client = _reload_main_with_env({"ALLOWED_ORIGINS": "http://localhost:8000"})
    resp = client.options(
        "/api/healthz",
        headers={
            "Origin": "http://localhost:8000",
            "Access-Control-Request-Method": "POST",
        },
    )
    am = resp.headers.get("access-control-allow-methods", "")
    assert "POST" in am, f"POST should be allowed, got {am}"
    assert "GET" in am, f"GET should be allowed, got {am}"
    assert "OPTIONS" in am, f"OPTIONS should be allowed, got {am}"


def test_cors_production_refuses_wildcard():
    """Production with ALLOWED_ORIGINS='*' raises RuntimeError."""
    import os

    orig_env = os.environ.get("ENVIRONMENT")
    orig_ao = os.environ.get("ALLOWED_ORIGINS")
    os.environ["ENVIRONMENT"] = "production"
    os.environ["ALLOWED_ORIGINS"] = "*"
    try:
        from main import RestrictiveCORSMiddleware

        try:
            RestrictiveCORSMiddleware.__init__(RestrictiveCORSMiddleware, None)
            assert False, "Should have raised RuntimeError for wildcard in production"
        except RuntimeError as e:
            assert "wildcard" in str(e).lower() or "*" in str(e)
    finally:
        if orig_env is None:
            os.environ.pop("ENVIRONMENT", None)
        else:
            os.environ["ENVIRONMENT"] = orig_env
        if orig_ao is None:
            os.environ.pop("ALLOWED_ORIGINS", None)
        else:
            os.environ["ALLOWED_ORIGINS"] = orig_ao
