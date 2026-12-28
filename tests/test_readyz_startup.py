"""Tests for /api/healthz and /api/readyz expectations in startup checks."""

from __future__ import annotations

from fastapi.testclient import TestClient

from backend.config import Settings
from backend.routers import health as health_mod
from main import app as root_app
from scripts.verify_all import verify_health_and_readyz


def _make_fetcher(client: TestClient):
    def _fetch(path: str):
        resp = client.get(path)
        return resp.status_code, resp.json()

    return _fetch


def test_healthz_and_readyz_clean_no_keys_demo_false(monkeypatch):
    """Without keys and DEMO_MODE=false, /api/healthz is 200 and /api/readyz is 503 degraded."""
    s = Settings(_env_file=None, DEMO_MODE=False, ENVIRONMENT="development")
    monkeypatch.setattr(health_mod, "get_settings", lambda: s)
    client = TestClient(root_app)

    summary, errors = verify_health_and_readyz(_make_fetcher(client), demo_mode=False)
    assert errors == [], errors
    assert summary["/api/healthz"] == 200
    assert summary["/api/readyz"] == "503 (degraded)"
    for expected_missing in (
        "llm",
        "supabase",
        "tavily",
        "apify",
        "admin_api_key",
        "twilio",
    ):
        assert expected_missing in summary["readyz_missing"], summary["readyz_missing"]


def test_healthz_and_readyz_demo_true(monkeypatch):
    """With DEMO_MODE=true and no keys, both /api/healthz and /api/readyz return 200 ok."""
    s = Settings(_env_file=None, DEMO_MODE=True, ENVIRONMENT="development")
    monkeypatch.setattr(health_mod, "get_settings", lambda: s)
    client = TestClient(root_app)

    summary, errors = verify_health_and_readyz(_make_fetcher(client), demo_mode=True)
    assert errors == [], errors
    assert summary["/api/healthz"] == 200
    assert summary["/api/readyz"] == "200 (ok)"


def test_verify_health_and_readyz_rejects_wrong_status_or_body():
    """Contract checker fails when status code, status label, or missing deps do not match."""

    def _bad_fetch(path: str):
        if path == "/api/healthz":
            return 200, {"status": "ok"}
        return 200, {
            "status": "ok",
            "environment": "development",
            "demo_mode": False,
            "dependencies": {"llm": "configured"},
        }

    _, errors = verify_health_and_readyz(_bad_fetch, demo_mode=False)
    assert any("expected 503" in e for e in errors), errors
    assert any("status='degraded'" in e for e in errors), errors
    assert any("'llm' marked missing" in e for e in errors), errors
