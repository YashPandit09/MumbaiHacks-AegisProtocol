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


def test_request_size_limit_rejects_large_content_length(monkeypatch):
    """Oversized Content-Length header on mutating API routes returns HTTP 413."""
    from backend.config import Settings

    s = Settings(_env_file=None, DEMO_MODE=True, MAX_BODY_BYTES=65536)
    monkeypatch.setattr(backend_main, "get_settings", lambda: s)
    backend_main.reset_rate_limiter()
    client = TestClient(root_app)
    resp = client.post(
        "/api/claims/submit",
        content=b"{}",
        headers={
            "Content-Type": "application/json",
            "Content-Length": str(65536 + 1),
        },
    )
    assert resp.status_code == 413
    assert resp.json()["detail"]["code"] == "payload_too_large"


def test_request_size_limit_rejects_large_body_without_header(monkeypatch):
    """Actual request body exceeding limit returns HTTP 413 even without Content-Length."""
    from backend.config import Settings

    s = Settings(_env_file=None, DEMO_MODE=True, MAX_BODY_BYTES=32)
    monkeypatch.setattr(backend_main, "get_settings", lambda: s)
    backend_main.reset_rate_limiter()
    client = TestClient(root_app)
    resp = client.post(
        "/api/claims/submit",
        content=b'{"claim_text":"' + (b"a" * 64) + b'"}',
        headers={"Content-Type": "application/json"},
    )
    assert resp.status_code == 413
    assert resp.json()["detail"]["code"] == "payload_too_large"


def test_rate_limit_default_and_healthz_exempt(monkeypatch):
    """General API routes enforce RATE_LIMIT_DEFAULT with Retry-After; healthz stays exempt."""
    from backend.config import Settings

    s = Settings(_env_file=None, DEMO_MODE=True, RATE_LIMIT_DEFAULT=2, RATE_LIMIT_SIDE_EFFECT=10)
    monkeypatch.setattr(backend_main, "get_settings", lambda: s)
    backend_main.reset_rate_limiter()
    client = TestClient(root_app)
    try:
        for _ in range(2):
            resp = client.get("/api/claims")
            assert resp.status_code != 429
        limited = client.get("/api/claims")
        assert limited.status_code == 429
        assert limited.json()["detail"]["code"] == "rate_limited"
        assert int(limited.headers["Retry-After"]) >= 1
        assert client.get("/api/healthz").status_code == 200
    finally:
        backend_main.reset_rate_limiter()


def test_rate_limit_side_effect_enforced(monkeypatch):
    """Side-effect POST routes enforce RATE_LIMIT_SIDE_EFFECT separately from default limit."""
    from backend.config import Settings
    from backend.db import database as db_mod
    from backend.routers import claims as claims_mod

    s = Settings(
        _env_file=None,
        DEMO_MODE=True,
        RATE_LIMIT_DEFAULT=60,
        RATE_LIMIT_SIDE_EFFECT=2,
        MAX_CLAIMS_PER_IP_PER_DAY=20,
    )
    monkeypatch.setattr(backend_main, "get_settings", lambda: s)
    monkeypatch.setattr(claims_mod, "get_settings", lambda: s)
    monkeypatch.setattr(db_mod, "get_settings", lambda: s)
    monkeypatch.setattr(claims_mod, "process_claim", lambda claim_id: None)
    db_mod.get_supabase_client.cache_clear()
    backend_main.reset_rate_limiter()
    client = TestClient(root_app)
    try:
        for _ in range(2):
            resp = client.post("/api/claims/submit", json={"claim_text": "test"})
            assert resp.status_code != 429
        limited = client.post("/api/claims/submit", json={"claim_text": "test"})
        assert limited.status_code == 429
        assert limited.json()["detail"]["code"] == "rate_limited"
        assert int(limited.headers["Retry-After"]) >= 1
    finally:
        backend_main.reset_rate_limiter()


def test_daily_claim_quota_enforced(monkeypatch):
    """POST /api/claims/submit enforces MAX_CLAIMS_PER_IP_PER_DAY per UTC day."""
    from backend.config import Settings
    from backend.db import database as db_mod
    from backend.routers import claims as claims_mod

    s = Settings(
        _env_file=None,
        DEMO_MODE=True,
        RATE_LIMIT_DEFAULT=60,
        RATE_LIMIT_SIDE_EFFECT=60,
        MAX_CLAIMS_PER_IP_PER_DAY=2,
    )
    monkeypatch.setattr(backend_main, "get_settings", lambda: s)
    monkeypatch.setattr(claims_mod, "get_settings", lambda: s)
    monkeypatch.setattr(db_mod, "get_settings", lambda: s)
    monkeypatch.setattr(claims_mod, "process_claim", lambda claim_id: None)
    db_mod.get_supabase_client.cache_clear()
    backend_main.reset_rate_limiter()
    client = TestClient(root_app)
    try:
        for i in range(2):
            r = client.post("/api/claims/submit", json={"claim_text": f"quota test {i}"})
            assert r.status_code != 429
        blocked = client.post("/api/claims/submit", json={"claim_text": "quota test 3"})
        assert blocked.status_code == 429
        assert blocked.json()["detail"]["code"] == "rate_limited"
        assert int(blocked.headers["Retry-After"]) >= 1
    finally:
        backend_main.reset_rate_limiter()


def test_xff_spoofing_ignored_unless_trusted_proxy_count_set(monkeypatch):
    """Spoofed X-Forwarded-For is ignored when TRUSTED_PROXY_COUNT=0 and read right-to-left otherwise."""
    from backend.config import Settings
    from backend.db import database as db_mod
    from backend.routers import claims as claims_mod

    s0 = Settings(_env_file=None, DEMO_MODE=True, RATE_LIMIT_DEFAULT=2, TRUSTED_PROXY_COUNT=0)
    monkeypatch.setattr(backend_main, "get_settings", lambda: s0)
    monkeypatch.setattr(claims_mod, "get_settings", lambda: s0)
    monkeypatch.setattr(db_mod, "get_settings", lambda: s0)
    db_mod.get_supabase_client.cache_clear()
    backend_main.reset_rate_limiter()
    client = TestClient(root_app)
    try:
        assert client.get("/api/claims", headers={"X-Forwarded-For": "1.1.1.1"}).status_code != 429
        assert client.get("/api/claims", headers={"X-Forwarded-For": "2.2.2.2"}).status_code != 429
        # Third request still shares socket peer IP because TRUSTED_PROXY_COUNT=0.
        r3 = client.get("/api/claims", headers={"X-Forwarded-For": "3.3.3.3"})
        assert r3.status_code == 429
    finally:
        backend_main.reset_rate_limiter()

    s1 = Settings(_env_file=None, DEMO_MODE=True, RATE_LIMIT_DEFAULT=1, TRUSTED_PROXY_COUNT=1)
    monkeypatch.setattr(backend_main, "get_settings", lambda: s1)
    try:
        # Leftmost spoofed IP differs, rightmost proxy hop matches -> blocked.
        assert (
            client.get("/api/claims", headers={"X-Forwarded-For": "9.9.9.9, 10.0.0.1"}).status_code
            != 429
        )
        assert (
            client.get("/api/claims", headers={"X-Forwarded-For": "8.8.8.8, 10.0.0.1"}).status_code
            == 429
        )
        assert (
            client.get("/api/claims", headers={"X-Forwarded-For": "8.8.8.8, 10.0.0.2"}).status_code
            != 429
        )
    finally:
        backend_main.reset_rate_limiter()


def test_rate_limiter_memory_is_bounded(monkeypatch):
    """Bucket storage evicts oldest entries instead of growing past _MAX_RATE_LIMIT_KEYS."""
    monkeypatch.setattr(backend_main, "_MAX_RATE_LIMIT_KEYS", 3)
    backend_main.reset_rate_limiter()
    try:
        for i in range(6):
            assert (
                backend_main._check_sliding_window(
                    backend_main._default_rate_buckets, f"10.0.0.{i}", 5, 60.0, 100.0 + i
                )
                == 0
            )
        assert len(backend_main._default_rate_buckets) <= 3
    finally:
        backend_main.reset_rate_limiter()


def test_security_headers_present(monkeypatch):
    """Root app attaches standard defensive headers and CSP on page, API, and error responses."""
    import main as root_main_mod
    from backend.config import Settings

    s_dev = Settings(_env_file=None, ENVIRONMENT="development", DEMO_MODE=True)
    monkeypatch.setattr(root_main_mod, "get_settings", lambda: s_dev)
    monkeypatch.setattr(backend_main, "get_settings", lambda: s_dev)
    backend_main.reset_rate_limiter()
    client = TestClient(root_app)

    for path, expected_status in (("/", 200), ("/api/healthz", 200), ("/does-not-exist", 404)):
        resp = client.get(path)
        assert resp.status_code == expected_status
        assert resp.headers.get("X-Content-Type-Options") == "nosniff"
        assert resp.headers.get("X-Frame-Options") == "DENY"
        assert resp.headers.get("Referrer-Policy") == "strict-origin-when-cross-origin"
        assert "camera=()" in (resp.headers.get("Permissions-Policy") or "")
        assert resp.headers.get("Cross-Origin-Opener-Policy") == "same-origin"
        csp = resp.headers.get("Content-Security-Policy") or ""
        assert "default-src 'self'" in csp
        assert "script-src 'self' https://cdn.jsdelivr.net" in csp
        assert "'unsafe-inline'" not in csp.split("script-src", 1)[1].split(";", 1)[0]
        assert "frame-ancestors 'none'" in csp
        assert "base-uri 'none'" in csp
        assert "form-action 'self'" in csp
        assert "Strict-Transport-Security" not in resp.headers

    # HSTS enabled only when ENVIRONMENT=production
    s_prod = Settings(_env_file=None, ENVIRONMENT="production", DEMO_MODE=True)
    monkeypatch.setattr(root_main_mod, "get_settings", lambda: s_prod)
    prod_resp = client.get("/api/healthz")
    assert prod_resp.headers.get("Strict-Transport-Security") == (
        "max-age=31536000; includeSubDomains"
    )


def test_post_requires_json_content_type(monkeypatch):
    """Non-JSON POST body on API routes returns HTTP 415."""
    from backend.config import Settings

    s = Settings(_env_file=None, DEMO_MODE=True)
    monkeypatch.setattr(backend_main, "get_settings", lambda: s)
    backend_main.reset_rate_limiter()
    client = TestClient(root_app)
    resp = client.post(
        "/api/claims/submit",
        content=b"claim_text=hello",
        headers={"Content-Type": "text/plain"},
    )
    assert resp.status_code == 415
    assert resp.json()["detail"]["code"] == "unsupported_media_type"
    assert "Content-Security-Policy" in resp.headers


def test_trusted_host_rejects_unknown_host():
    """TrustedHostMiddleware blocks disallowed Host headers with HTTP 400."""
    client = TestClient(root_app)
    resp = client.get("/api/healthz", headers={"Host": "evil.example"})
    assert resp.status_code == 400
    assert resp.headers.get("X-Content-Type-Options") == "nosniff"


def test_enable_docs_false_hides_docs_and_openapi(monkeypatch):
    """ENABLE_DOCS=false returns HTTP 404 for /api/docs and /api/openapi.json."""
    from backend.config import Settings

    s = Settings(_env_file=None, DEMO_MODE=True, ENABLE_DOCS=False)
    monkeypatch.setattr(backend_main, "get_settings", lambda: s)
    backend_main.reset_rate_limiter()
    client = TestClient(root_app)
    assert client.get("/api/docs").status_code == 404
    assert client.get("/api/openapi.json").status_code == 404


def test_frontend_no_inline_scripts():
    """No HTML page in frontend/ uses inline <script> blocks."""
    hits = []
    for html_file in sorted(FRONTEND_DIR.glob("*.html")):
        text = html_file.read_text(encoding="utf-8", errors="ignore")
        if re.search(r"<script(?![^>]*\bsrc=)[^>]*>", text, re.I):
            hits.append(html_file.name)
    assert not hits, f"Found inline <script> blocks: {hits}"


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
    """When ADMIN_API_KEY is set, admin-only routes require X-API-Key or Bearer token."""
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

    # Admin route: missing key -> 401
    r_missing = client.post(
        "/api/deploy-response", json={"event_id": 1, "response_type": "ceo_alert"}
    )
    assert r_missing.status_code == 401
    assert r_missing.json()["detail"]["code"] == "unauthorized"

    # Admin route: wrong key -> 401
    r_wrong = client.post(
        "/api/deploy-response",
        json={"event_id": 1, "response_type": "ceo_alert"},
        headers={"X-API-Key": "wrong-key"},
    )
    assert r_wrong.status_code == 401

    # Valid X-API-Key -> passes auth (not 401)
    r_hdr = client.post(
        "/api/deploy-response",
        json={"event_id": 1, "response_type": "ceo_alert"},
        headers={"X-API-Key": "test-admin-secret-key-123456"},
    )
    assert r_hdr.status_code != 401

    # Valid Authorization: Bearer -> passes auth (not 401)
    r_bearer = client.post(
        "/api/deploy-response",
        json={"event_id": 1, "response_type": "ceo_alert"},
        headers={"Authorization": "Bearer test-admin-secret-key-123456"},
    )
    assert r_bearer.status_code != 401

    # Apify-backed trending scan is admin-only
    r_apify_missing = client.post(
        "/api/trending/scan",
        json={"asset_name": "Test", "identifiers": {"hashtag": "#test"}},
    )
    assert r_apify_missing.status_code == 401

    # Health endpoint stays exempt
    assert client.get("/api/healthz").status_code == 200


def test_admin_api_key_fails_closed_in_production(monkeypatch):
    """ENVIRONMENT=production (non-demo) without ADMIN_API_KEY fails closed on admin routes."""
    from backend import auth as auth_mod
    from backend.config import Settings

    s = Settings(_env_file=None, ENVIRONMENT="production", DEMO_MODE=False, ADMIN_API_KEY=None)
    monkeypatch.setattr(auth_mod, "get_settings", lambda: s)
    backend_main.reset_rate_limiter()
    client = TestClient(root_app)

    for path, payload in (
        ("/api/deploy-response", {"event_id": 1, "response_type": "official_denial"}),
        ("/api/personal/scan", {"name": "Test VIP"}),
        (
            "/api/trending/scan",
            {"asset_name": "Test", "identifiers": {"instagram_url": "https://instagram.com/x"}},
        ),
    ):
        resp = client.post(path, json=payload)
        assert resp.status_code == 503, f"{path} returned {resp.status_code}"
        assert resp.json()["detail"]["code"] == "admin_not_configured"


def test_public_routes_work_in_production_with_and_without_admin_key(monkeypatch):
    """Public demo routes remain accessible in production regardless of ADMIN_API_KEY."""
    from backend import auth as auth_mod
    from backend.agents.trending_agent import TrendingAgent
    from backend.config import Settings
    from backend.db import database as db_mod
    from backend.routers import agents as agents_mod
    from backend.routers import claims as claims_mod
    from backend.routers import dashboard as dashboard_mod
    from backend.routers import health as health_mod
    from backend.services import intelligence as intel_mod

    monkeypatch.setattr(
        TrendingAgent,
        "fetch_news",
        lambda self, kw, limit=5: [
            {
                "title": f"News {kw}",
                "link": "https://news.example/1",
                "published": "",
                "source": "Ex",
            }
        ],
    )
    monkeypatch.setattr(
        claims_mod,
        "process_claim",
        lambda claim_id: None,
    )

    for admin_key in (None, "test-prod-admin-key-987654321"):
        s = Settings(
            _env_file=None,
            ENVIRONMENT="production",
            DEMO_MODE=True,
            ADMIN_API_KEY=admin_key,
            RATE_LIMIT_DEFAULT=100,
            RATE_LIMIT_SIDE_EFFECT=100,
            MAX_CLAIMS_PER_IP_PER_DAY=100,
        )
        import backend.config as cfg_mod
        from backend.agents import research_agent as ra_mod
        from backend.agents import trending_agent as tr_mod
        from backend.services import claim_pipeline as cp_mod
        from backend.services import llm_client as llm_mod
        from backend.services import search_client as sc_mod

        for mod in (
            cfg_mod,
            auth_mod,
            backend_main,
            claims_mod,
            dashboard_mod,
            agents_mod,
            health_mod,
            db_mod,
            intel_mod,
            ra_mod,
            tr_mod,
            cp_mod,
            llm_mod,
            sc_mod,
        ):
            monkeypatch.setattr(mod, "get_settings", lambda s=s: s)
        db_mod.get_supabase_client.cache_clear()
        backend_main.reset_rate_limiter()
        client = TestClient(root_app)

        for method, path, body in (
            ("GET", "/api/healthz", None),
            ("GET", "/api/readyz", None),
            ("GET", "/api/claims", None),
            ("GET", "/api/dashboard/claims", None),
            ("GET", "/api/trending-news", None),
            ("POST", "/api/claims/submit", {"claim_text": "Public prod check"}),
            ("POST", "/api/explain-claim", {"claim": "Test claim", "verdict": "False"}),
            ("POST", "/api/trending/scan", {"asset_name": "Test"}),
            ("POST", "/api/scout/analyze", {"ticker": "DEMO.NS"}),
            ("POST", "/api/defense/generate", {"rumor_text": "Test rumor"}),
        ):
            resp = client.get(path) if method == "GET" else client.post(path, json=body)
            assert resp.status_code != 401, (
                f"{method} {path} unexpectedly returned 401 (admin_key={bool(admin_key)})"
            )
            detail = (
                resp.json().get("detail")
                if resp.headers.get("content-type", "").startswith("application/json")
                and isinstance(resp.json(), dict)
                else None
            )
            if isinstance(detail, dict):
                assert detail.get("code") != "admin_not_configured", (
                    f"{method} {path} failed closed"
                )


def test_startup_warns_when_admin_key_missing_in_production(monkeypatch, caplog):
    """Lifespan logs a clear warning when production starts without ADMIN_API_KEY."""
    import main as root_main_mod
    from backend.config import Settings

    s = Settings(_env_file=None, ENVIRONMENT="production", DEMO_MODE=False, ADMIN_API_KEY=None)
    monkeypatch.setattr(root_main_mod, "get_settings", lambda: s)
    monkeypatch.setattr(backend_main, "get_settings", lambda: s)
    with caplog.at_level("WARNING"):
        with TestClient(root_app):
            pass
    assert any(
        "ADMIN_API_KEY is not configured in production" in rec.getMessage()
        for rec in caplog.records
    )


def test_frontend_admin_key_never_persisted():
    """Frontend JS handling admin keys must keep them strictly in memory."""
    checked = 0
    for js_file in sorted(FRONTEND_DIR.glob("*.js")):
        text = js_file.read_text(encoding="utf-8", errors="ignore")
        if "adminApiKey" in text or "X-API-Key" in text:
            checked += 1
            for forbidden in (
                "localStorage",
                "sessionStorage",
                "document.cookie",
                "URLSearchParams",
                "location.search",
            ):
                assert forbidden not in text, (
                    f"{js_file.name} must not persist admin key via {forbidden}"
                )
    assert checked >= 2, f"Expected >=2 admin-aware frontend JS files, found {checked}"


def test_dashboard_claims_verdicts_normalized():
    """Dashboard API maps WELFake 0/1 labels to True/False (no raw ints/corrupt rows)."""
    client = TestClient(root_app)
    resp = client.get("/api/dashboard/claims?fresh=true")
    assert resp.status_code == 200
    items = resp.json()
    assert len(items) > 0
    for item in items:
        assert item["verdict"] in ("True", "False"), f"Bad verdict: {item!r}"
