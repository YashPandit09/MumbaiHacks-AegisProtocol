"""Smoke test: verify all routes on the ROOT FastAPI app.

Uses FastAPI TestClient (no network, no server process needed).
Prints a table of method | path | status for key endpoints.
Asserts:
  - No route path contains /api/api (double prefix)
  - No route is registered twice (same method + path)
  - /api/api/... URLs return 404
Exits non-zero on any violation.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402
from main import app  # noqa: E402

client = TestClient(app)

# Endpoints to smoke-test: (method, path, optional json body)
TEST_CASES = [
    ("GET", "/", None),
    ("GET", "/dashboard", None),
    ("GET", "/agents", None),
    ("GET", "/about", None),
    ("GET", "/submit", None),
    ("GET", "/api/healthz", None),
    ("GET", "/api/dashboard/claims", None),
    ("GET", "/api/docs", None),
    ("GET", "/api/openapi.json", None),
    ("POST", "/api/explain-claim", {"claim": "Test claim", "verdict": "False"}),
    ("POST", "/api/claims/submit", {"claim_text": "The moon is made of green cheese"}),
    ("POST", "/api/trending/scan", {"asset_name": "Test"}),
    ("POST", "/api/defense/generate", {"rumor_text": "Test rumor"}),
    ("GET", "/api/trending-news", None),
    ("POST", "/api/personal/scan", {"name": "Test VIP"}),
    ("GET", "/api/war-room/signals", None),
    ("GET", "/api/feed/live", None),
]

print("=" * 70)
print("SMOKE TEST: method | path | status")
print("=" * 70)

failures = []
for method, path, body in TEST_CASES:
    try:
        if method == "GET":
            resp = client.get(path)
        else:
            resp = client.post(path, json=body)
        status = resp.status_code
        flag = "OK" if status < 500 else "FAIL"
        if status >= 500:
            failures.append((method, path, status, resp.text[:200]))
        print(f"{flag}  {method} {path:45s} {status}")
    except Exception as exc:  # noqa: BLE001
        failures.append((method, path, "EXCEPTION", str(exc)[:200]))
        print(f"EXC  {method} {path:45s} EXCEPTION: {exc}")

print("=" * 70)

# --- Assertions ---
errors = []

# 1. No route path contains /api/api
all_routes = []
for route in app.routes:
    if hasattr(route, "path"):
        all_routes.append(route.path)

double_api = [p for p in all_routes if "/api/api" in p]
if double_api:
    errors.append(f"DOUBLE-PREFIX ROUTES FOUND: {double_api}")
else:
    print("PASS: No route path contains /api/api")

# 2. No route registered twice (same method + path)
method_path_pairs = []
for route in app.routes:
    if hasattr(route, "path") and hasattr(route, "methods"):
        for m in route.methods:
            method_path_pairs.append((m, route.path))

seen = set()
dupes = []
for pair in method_path_pairs:
    if pair in seen:
        dupes.append(pair)
    seen.add(pair)

if dupes:
    errors.append(f"DUPLICATE ROUTES FOUND: {dupes}")
else:
    print("PASS: No duplicate method+path routes")

# 3. /api/api/... URLs return 404
double_api_test_paths = ["/api/api/healthz", "/api/api/trending/scan", "/api/api/dashboard/claims"]
for test_path in double_api_test_paths:
    resp = client.get(test_path)
    if resp.status_code != 404:
        errors.append(
            f"/api/api/{test_path.split('/api/api/')[1]} returned {resp.status_code}, expected 404"
        )
    else:
        print(f"PASS: GET {test_path} -> 404 (double-prefix correctly rejected)")

# 4. Report any 5xx failures from smoke tests
if failures:
    errors.append(f"SMOKE TEST 5xx FAILURES: {failures}")

print("=" * 70)
if errors:
    print("SMOKE TEST FAILED:")
    for e in errors:
        print(f"  - {e}")
    sys.exit(1)
else:
    print("SMOKE TEST PASSED: all assertions satisfied")
    sys.exit(0)
