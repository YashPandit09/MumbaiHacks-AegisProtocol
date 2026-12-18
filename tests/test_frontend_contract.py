"""Frontend <-> API contract test.

Parses every fetch() call in frontend/*.html and frontend/*.js and verifies
that the method + path exists in the root FastAPI app's OpenAPI schema, and
that required body fields are present in the call's JSON body.

Uses the shared URL parser in scripts/frontend_urls.py so the same resolution
logic is applied by tests and by scripts/verify_all.py.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(REPO_ROOT / "scripts"))

from frontend_urls import collect_frontend_fetch_calls, resolve_url_template  # noqa: E402

FRONTEND_DIR = REPO_ROOT / "frontend"


def get_openapi_routes() -> dict:
    """Return {(method, path): required_fields} from the root app's OpenAPI."""
    from main import app

    client = TestClient(app)
    resp = client.get("/api/openapi.json")
    assert resp.status_code == 200, f"OpenAPI schema not available: {resp.status_code}"
    schema = resp.json()

    routes = {}
    for path, methods in schema.get("paths", {}).items():
        for method, spec in methods.items():
            if method.upper() not in ("GET", "POST", "PUT", "DELETE", "PATCH"):
                continue
            rb = spec.get("requestBody", {})
            content = rb.get("content", {})
            json_media = content.get("application/json", {})
            schema_ref = json_media.get("schema", {})
            required = []
            if "$ref" in schema_ref:
                ref_name = schema_ref["$ref"].split("/")[-1]
                comp_schema = (
                    schema.get("components", {})
                    .get("schemas", {})
                    .get(ref_name, {})
                )
                required = comp_schema.get("required", [])
            else:
                required = schema_ref.get("required", [])
            routes[(method.upper(), path)] = required
    return routes


def _segment_tuple(url: str) -> tuple:
    """Normalize a URL path into a segment tuple, replacing path params with {param}."""
    url = url.split("?", 1)[0].split("#", 1)[0]
    parts = [p for p in url.split("/") if p]
    return tuple("{param}" if (p.startswith("{") and p.endswith("}")) else p for p in parts)


def test_frontend_fetch_calls_match_openapi():
    """Every frontend fetch() must match an OpenAPI route (method + path)."""
    routes = get_openapi_routes()
    calls = collect_frontend_fetch_calls()

    assert calls, "No fetch() calls found in frontend — test may be missing coverage"

    errors = []
    for call in calls:
        method = call["method"]
        url = call["url"]
        # OpenAPI paths for the mounted backend do NOT include the /api prefix,
        # so strip it for comparison.
        if url.startswith("/api/"):
            url = url[len("/api") :]
        elif url == "/api":
            url = ""

        frontend_segs = _segment_tuple(url)

        matched = False
        for (route_method, route_path) in routes:
            if route_method != method:
                continue
            route_segs = _segment_tuple(route_path)
            if frontend_segs == route_segs:
                matched = True
                key = (method, route_path)
                break

        if not matched:
            errors.append(
                f"{call['file']}:{call['line']} — {method} {url} not found in OpenAPI routes"
            )
            continue

        # Check required body fields for POST/PUT/PATCH
        if method in ("POST", "PUT", "PATCH"):
            required = routes[key]
            missing = [f for f in required if f not in call["body_keys"]]
            if missing:
                errors.append(
                    f"{call['file']}:{call['line']} — {method} {url} missing required body fields: {missing}"
                )

    if errors:
        pytest.fail(
            "Frontend <-> API contract violations:\n" + "\n".join(errors)
        )


def test_resolve_url_template_apibase():
    """${API_BASE} resolves to /api."""
    assert resolve_url_template("${API_BASE}/dashboard/claims") == "/api/dashboard/claims"


def test_resolve_url_template_window_backend_base():
    """window.BACKEND_BASE resolves to /api."""
    assert resolve_url_template("window.BACKEND_BASE/dashboard/claims") == "/api/dashboard/claims"


def test_resolve_url_template_params():
    """encodeURIComponent and ${...} become {param}."""
    assert (
        resolve_url_template("/api/claims/${claim_id}")
        == "/api/claims/{param}"
    )
    assert (
        resolve_url_template('/api/claims/${encodeURIComponent(claimId)}')
        == "/api/claims/{param}"
    )


def test_resolve_url_template_stray_braces():
    """Malformed braces like {param}} are normalized to {param}."""
    assert resolve_url_template("/api/claims/{param}}") == "/api/claims/{param}"


def test_resolve_url_template_query_string_preserved():
    """Query strings are preserved."""
    assert (
        resolve_url_template("/api/search?q=${q}")
        == "/api/search?q={param}"
    )
