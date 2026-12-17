"""Frontend <-> API contract test.

Parses every fetch()/XHR call in frontend/*.html and frontend/*.js and
verifies that the method + path exists in the root FastAPI app's OpenAPI
schema, and that required body fields are present in the call's JSON body.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

REPO_ROOT = Path(__file__).resolve().parent.parent
FRONTEND_DIR = REPO_ROOT / "frontend"

# Match fetch(url, { method: '...', ... }) and fetch(url, options) patterns.
FETCH_RE = re.compile(
    r"fetch\s*\(\s*(?:`([^`]+)`|\"([^\"]+)\"|'([^']+)')\s*,\s*(\{.*?\})\s*\)",
    re.DOTALL,
)
# Match fetch(url) with no options (defaults to GET).
FETCH_NO_OPTS_RE = re.compile(
    r"fetch\s*\(\s*(?:`([^`]+)`|\"([^\"])\"|'([^']+)')\s*\)",
    re.DOTALL,
)


def _normalize_path_segments(url: str) -> tuple:
    """Normalize a URL path into a tuple of segments, replacing path params with {param}."""
    # Remove query string and fragment
    url = url.split("?", 1)[0].split("#", 1)[0]
    # Remove leading slash, split
    parts = [p for p in url.split("/") if p]
    norm = []
    for p in parts:
        # Replace template placeholders ${...} or path params {..} with {param}
        if (p.startswith("${") and p.endswith("}")) or (p.startswith("{") and p.endswith("}")):
            norm.append("{param}")
        else:
            norm.append(p)
    return tuple(norm)


def _extract_url(template: str) -> str:
    """Extract a path from a fetch URL template."""
    url = template
    # Remove surrounding quotes/backticks if present
    url = url.strip().strip("`").strip('"').strip("'")
    # Resolve API_BASE template variable to /api
    url = re.sub(r"\$\{\s*API_BASE\s*\}", "/api", url)
    url = url.replace("window.BACKEND_BASE", "/api")
    # Collapse double slashes
    url = re.sub(r"/{2,}", "/", url)
    return url


def collect_frontend_fetch_calls() -> list[dict]:
    """Scan frontend files and return list of {file, line, method, url, body_keys}."""
    calls = []
    for f in sorted(FRONTEND_DIR.rglob("*.html")) + sorted(FRONTEND_DIR.rglob("*.js")):
        text = f.read_text(errors="ignore")
        for i, line in enumerate(text.splitlines(), start=1):
            for m in FETCH_RE.finditer(line):
                url_tmpl = m.group(1) or m.group(2) or m.group(3)
                opts = m.group(4)
                url = _extract_url(url_tmpl)
                calls.append(
                    {
                        "file": f.name,
                        "line": i,
                        "method": _parse_method(opts),
                        "url": url,
                        "body_keys": _parse_body_keys(opts),
                    }
                )
            # Also catch fetch(url) with no options
            for m in FETCH_NO_OPTS_RE.finditer(line):
                url_tmpl = m.group(1) or m.group(2) or m.group(3)
                url = _extract_url(url_tmpl)
                calls.append(
                    {
                        "file": f.name,
                        "line": i,
                        "method": "GET",
                        "url": url,
                        "body_keys": [],
                    }
                )
    return calls


def _parse_method(options_str: str) -> str:
    """Extract method from fetch options object string."""
    m = re.search(r"method\s*:\s*['\"]([^'\"]+)['\"]", options_str)
    return m.group(1).upper() if m else "GET"


def _parse_body_keys(options_str: str) -> list[str]:
    """Extract top-level keys from JSON.stringify({...}) body."""
    m = re.search(r"JSON\.stringify\(\s*\{([^}]*)\}", options_str)
    if not m:
        return []
    inner = m.group(1)
    keys = re.findall(r"['\"]([^'\"]+)['\"]\s*:", inner)
    return keys


def collect_frontend_fetch_calls() -> list[dict]:
    """Scan frontend files and return list of {file, line, method, url, body_keys}."""
    calls = []
    for f in sorted(FRONTEND_DIR.rglob("*.html")) + sorted(FRONTEND_DIR.rglob("*.js")):
        text = f.read_text(errors="ignore")
        for i, line in enumerate(text.splitlines(), start=1):
            for m in FETCH_RE.finditer(line):
                url_tmpl = m.group(1) or m.group(2) or m.group(3)
                opts = m.group(4)
                url = _extract_url(url_tmpl)
                calls.append(
                    {
                        "file": f.name,
                        "line": i,
                        "method": _parse_method(opts),
                        "url": url,
                        "body_keys": _parse_body_keys(opts),
                    }
                )
            # Also catch fetch(url) with no options
            for m in FETCH_NO_OPTS_RE.finditer(line):
                url_tmpl = m.group(1) or m.group(2) or m.group(3)
                url = _extract_url(url_tmpl)
                calls.append(
                    {
                        "file": f.name,
                        "line": i,
                        "method": "GET",
                        "url": url,
                        "body_keys": [],
                    }
                )
    return calls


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
            # Check requestBody for required fields
            required = []
            rb = spec.get("requestBody", {})
            content = rb.get("content", {})
            json_media = content.get("application/json", {})
            schema_ref = json_media.get("schema", {})
            # Handle $ref
            if "$ref" in schema_ref:
                ref_name = schema_ref["$ref"].split("/")[-1]
                comp_schema = schema.get("components", {}).get("schemas", {}).get(ref_name, {})
                required = comp_schema.get("required", [])
            else:
                required = schema_ref.get("required", [])
            routes[(method.upper(), path)] = required
    return routes


def test_frontend_fetch_calls_match_openapi():
    """Every frontend fetch() must match an OpenAPI route (method + path)."""
    routes = get_openapi_routes()
    calls = collect_frontend_fetch_calls()

    assert calls, "No fetch() calls found in frontend — test may be missing coverage"

    errors = []
    for call in calls:
        method = call["method"]
        url = call["url"]
        # Normalize URL: ensure it starts with /
        if not url.startswith("/"):
            url = "/" + url
        # Strip the /api mount prefix for comparison with OpenAPI paths
        if url.startswith("/api/"):
            url = url[len("/api"):]
        elif url == "/api":
            url = ""
        # Normalize both frontend URL and OpenAPI paths to segment tuples
        frontend_segs = _normalize_path_segments(url)
        matched = False
        for (route_method, route_path) in routes:
            if route_method != method:
                continue
            route_segs = _normalize_path_segments(route_path)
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
        pytest.fail("Frontend <-> API contract violations:\n" + "\n".join(errors))

