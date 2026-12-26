"""Tests for API security middleware, headers, and frontend static hygiene."""

import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient

import backend.main as backend_main
from main import app as root_app

REPO_ROOT = Path(__file__).resolve().parent.parent
FRONTEND_DIR = REPO_ROOT / "frontend"


def test_request_size_limit_rejects_large_content_length():
    """Oversized Content-Length header on mutating API routes returns HTTP 413."""
    backend_main.reset_rate_limiter()
    client = TestClient(root_app)
    resp = client.post(
        "/api/claims/submit",
        content=b"{}",
        headers={
            "Content-Type": "application/json",
            "Content-Length": str(backend_main.MAX_REQUEST_BODY_BYTES + 1),
        },
    )
    assert resp.status_code == 413
    assert resp.json()["detail"]["code"] == "payload_too_large"


def test_request_size_limit_rejects_large_body_without_header(monkeypatch):
    """Actual request body exceeding limit returns HTTP 413 even without Content-Length."""
    backend_main.reset_rate_limiter()
    monkeypatch.setattr(backend_main, "MAX_REQUEST_BODY_BYTES", 32)
    client = TestClient(root_app)
    resp = client.post(
        "/api/claims/submit",
        content=b'{"claim_text":"' + (b"a" * 64) + b'"}',
        headers={"Content-Type": "application/json"},
    )
    assert resp.status_code == 413
    assert resp.json()["detail"]["code"] == "payload_too_large"


def test_rate_limit_enforced_and_healthz_exempt(monkeypatch):
    """Mutating API routes return HTTP 429 with Retry-After past the window limit."""
    backend_main.reset_rate_limiter()
    monkeypatch.setattr(backend_main, "RATE_LIMIT_REQUESTS", 2)
    client = TestClient(root_app)
    try:
        for _ in range(2):
            resp = client.post("/api/claims/submit", json={"claim_text": "test"})
            assert resp.status_code != 429
        limited = client.post("/api/claims/submit", json={"claim_text": "test"})
        assert limited.status_code == 429
        assert limited.json()["detail"]["code"] == "rate_limited"
        assert int(limited.headers["Retry-After"]) >= 1
        # Health endpoints remain exempt
        assert client.get("/api/healthz").status_code == 200
    finally:
        backend_main.reset_rate_limiter()


def test_security_headers_present():
    """Root app attaches standard defensive HTTP response headers."""
    client = TestClient(root_app)
    resp = client.get("/api/healthz")
    assert resp.headers.get("X-Content-Type-Options") == "nosniff"
    assert resp.headers.get("X-Frame-Options") == "DENY"
    assert resp.headers.get("Referrer-Policy") == "strict-origin-when-cross-origin"


def test_frontend_no_inline_event_handlers():
    """No HTML page in frontend/ uses inline on*= event handler attributes."""
    hits = []
    for html_file in sorted(FRONTEND_DIR.glob("*.html")):
        text = html_file.read_text(encoding="utf-8", errors="ignore")
        for m in re.finditer(r'\son[a-z]+=["\']', text):
            hits.append(f"{html_file.name}: {m.group(0).strip()}")
    assert not hits, f"Found inline event handlers: {hits}"


def test_frontend_external_scripts_have_sri():
    """Every external <script src='http...'> tag carries SHA-384 integrity and crossorigin."""
    missing = []
    for html_file in sorted(FRONTEND_DIR.glob("*.html")):
        text = html_file.read_text(encoding="utf-8", errors="ignore")
        for m in re.finditer(r'<script[^>]+src=["\'](https?://[^"\']+|//[^"\']+)["\'][^>]*>', text):
            tag = m.group(0)
            if 'integrity="sha384-' not in tag or 'crossorigin="anonymous"' not in tag:
                missing.append(f"{html_file.name}: {tag}")
    assert not missing, f"External scripts missing SRI/crossorigin: {missing}"


def test_admin_api_key_enforced_when_configured(monkeypatch):
    """When ADMIN_API_KEY is set, mutating routes require X-API-Key or Bearer token."""
    from backend import auth as auth_mod
    from backend.config import Settings

    s = Settings(
        _env_file=None,
        DEMO_MODE=True,
        ADMIN_API_KEY="test-admin-secret-key-123456",
    )
    monkeypatch.setattr(auth_mod, "get_settings", lambda: s)
    backend_main.reset_rate_limiter()
    client = TestClient(root_app)

    # Missing key -> 401
    r_missing = client.post("/api/claims/submit", json={"claim_text": "hello"})
    assert r_missing.status_code == 401
    assert r_missing.json()["detail"]["code"] == "unauthorized"

    # Wrong key -> 401
    r_wrong = client.post(
        "/api/claims/submit",
        json={"claim_text": "hello"},
        headers={"X-API-Key": "wrong-key"},
    )
    assert r_wrong.status_code == 401

    # Valid X-API-Key -> passes auth (not 401)
    r_hdr = client.post(
        "/api/claims/submit",
        json={"claim_text": "hello"},
        headers={"X-API-Key": "test-admin-secret-key-123456"},
    )
    assert r_hdr.status_code != 401

    # Valid Authorization: Bearer -> passes auth (not 401)
    r_bearer = client.post(
        "/api/claims/submit",
        json={"claim_text": "hello"},
        headers={"Authorization": "Bearer test-admin-secret-key-123456"},
    )
    assert r_bearer.status_code != 401

    # Health endpoint stays exempt
    assert client.get("/api/healthz").status_code == 200


def test_admin_api_key_fails_closed_in_production(monkeypatch):
    """ENVIRONMENT=production (non-demo) without ADMIN_API_KEY returns HTTP 503."""
    from backend import auth as auth_mod
    from backend.config import Settings

    s = Settings(_env_file=None, ENVIRONMENT="production", DEMO_MODE=False, ADMIN_API_KEY=None)
    monkeypatch.setattr(auth_mod, "get_settings", lambda: s)
    backend_main.reset_rate_limiter()
    client = TestClient(root_app)

    resp = client.post("/api/defense/generate", json={"rumor_text": "test"})
    assert resp.status_code == 503
    assert resp.json()["detail"]["code"] == "admin_key_missing"


def test_dashboard_claims_verdicts_normalized():
    """Dashboard API maps WELFake 0/1 labels to True/False (no raw ints/corrupt rows)."""
    client = TestClient(root_app)
    resp = client.get("/api/dashboard/claims?fresh=true")
    assert resp.status_code == 200
    items = resp.json()
    assert len(items) > 0
    for item in items:
        assert item["verdict"] in ("True", "False"), f"Bad verdict: {item!r}"
