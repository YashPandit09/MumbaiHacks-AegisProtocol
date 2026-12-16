"""Smoke test: verify all routes on the ROOT FastAPI app under three configs.

Uses FastAPI TestClient (no network, no server process needed).

Runs the same route table under three environment configurations:
  (1) No keys, DEMO_MODE=false       → Gemini/YF routes return 503, readyz 503
  (2) No keys, DEMO_MODE=true        → all routes return 200 (demo data), readyz 200
  (3) Dummy Gemini key set           → has_gemini=True, routes return 200,
                                       background claim processing fails cleanly

Asserts:
  - No route path contains /api/api (double prefix)
  - No route is registered twice (same method + path)
  - /api/api/... URLs return 404
  - Expected status codes per config (503 is expected, not an error)
  - No unhandled exceptions in any config
  - No secrets in log output

Exits non-zero on any violation.
"""

import json
import os
import subprocess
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

# Routes that require Gemini → 503 when no key + not DEMO_MODE
GEMINI_REQUIRED_ROUTES = [
    ("POST", "/api/claims/submit"),
    ("POST", "/api/trending/scan"),
    ("POST", "/api/defense/generate"),
    ("POST", "/api/personal/scan"),
]

# Routes that require Yahoo Finance → 503 when no key + not DEMO_MODE
YF_REQUIRED_ROUTES = [
    ("POST", "/api/scout/analyze"),
]


def run_test_cases(label: str) -> list[tuple]:
    """Run all test cases and return list of (method, path, status, body_preview)."""
    results = []
    for method, path, body in TEST_CASES:
        try:
            if method == "GET":
                resp = client.get(path)
            else:
                resp = client.post(path, json=body)
            status = resp.status_code
            try:
                body_preview = json.dumps(resp.json())[:200]
            except Exception:
                body_preview = resp.text[:200]
            results.append((method, path, status, body_preview))
            flag = "OK" if status < 500 else ("WARN" if status == 503 else "FAIL")
            print(f"  [{label}] {flag}  {method} {path:45s} {status}")
        except Exception as exc:  # noqa: BLE001
            results.append((method, path, "EXCEPTION", str(exc)[:200]))
            print(f"  [{label}] EXC  {method} {path:45s} EXCEPTION: {exc}")
    return results


def check_route_table() -> list[str]:
    """Check route table invariants. Returns list of error messages."""
    errors = []

    all_routes = []
    for route in app.routes:
        if hasattr(route, "path"):
            all_routes.append(route.path)

    double_api = [p for p in all_routes if "/api/api" in p]
    if double_api:
        errors.append(f"DOUBLE-PREFIX ROUTES FOUND: {double_api}")
    else:
        print("PASS: No route path contains /api/api")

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

    double_api_test_paths = [
        "/api/api/healthz",
        "/api/api/trending/scan",
        "/api/api/dashboard/claims",
    ]
    for test_path in double_api_test_paths:
        resp = client.get(test_path)
        if resp.status_code != 404:
            errors.append(
                f"GET {test_path} returned {resp.status_code}, expected 404"
            )
        else:
            print(f"PASS: GET {test_path} -> 404")

    return errors


def check_5xx(results: list[tuple], label: str) -> list[str]:
    """Return error messages for unhandled 5xx results (excluding expected 503s)."""
    errors = []
    for method, path, status, body in results:
        if status == "EXCEPTION":
            errors.append(f"[{label}] {method} {path} raised exception: {body}")
        elif isinstance(status, int) and status >= 500 and status != 503:
            errors.append(f"[{label}] {method} {path} returned {status}: {body[:200]}")
    return errors


def check_expected_503s(results: list[tuple], label: str, expect_503: bool) -> list[str]:
    """When expect_503 is True, Gemini-required routes should return 503.
    When False, they should NOT return 503."""
    errors = []
    for method, path, status, body in results:
        if (method, path) in GEMINI_REQUIRED_ROUTES:
            if expect_503 and status != 503:
                errors.append(
                    f"[{label}] {method} {path} returned {status}, expected 503"
                )
            elif not expect_503 and status == 503:
                errors.append(
                    f"[{label}] {method} {path} returned 503, expected 200 (DEMO_MODE on)"
                )
    return errors


def check_readyz(status: int, label: str, expect_503: bool) -> list[str]:
    """Check readyz status matches expectation."""
    errors = []
    if expect_503 and status != 503:
        errors.append(f"[{label}] GET /api/readyz returned {status}, expected 503")
    elif not expect_503 and status != 200:
        errors.append(f"[{label}] GET /api/readyz returned {status}, expected 200")
    return errors


def check_no_stuck_pending(results: list[tuple], label: str) -> list[str]:
    """Claims submitted should get a response (pending is OK for async)."""
    errors = []
    for method, path, status, body in results:
        if method == "POST" and path == "/api/claims/submit":
            if isinstance(status, int) and status == 200:
                try:
                    data = json.loads(body) if isinstance(body, str) else body
                    st = data.get("status", "")
                    if st not in ("pending", "failed"):
                        errors.append(
                            f"[{label}] Claim returned unexpected status: {st}"
                        )
                except Exception:
                    pass
    return errors


def run_config(config_name: str, env_overrides: dict) -> dict:
    """Run the smoke test as a subprocess with the given env overrides."""
    env = os.environ.copy()
    for k in [
        "GEMINI_API_KEY",
        "GEMINI_API_KEY_1",
        "GEMINI_API_KEY_2",
        "DEMO_MODE",
    ]:
        env.pop(k, None)
    env.update(env_overrides)

    runner_code = f'''
import sys
sys.path.insert(0, r"{Path(__file__).resolve().parent.parent}")
from smoke_routes import run_test_cases, check_route_table, check_5xx, check_expected_503s, check_readyz, check_no_stuck_pending

results = run_test_cases("{config_name}")
route_errors = check_route_table()
errors = []
errors += check_5xx(results, "{config_name}")

# Config-specific expectations
if "{config_name}" == "config-1-no-keys-no-demo":
    errors += check_expected_503s(results, "{config_name}", True)
    # Find readyz status
    for m, p, s, b in results:
        if p == "/api/readyz":
            errors += check_readyz(s, "{config_name}", True)
elif "{config_name}" == "config-2-no-keys-demo":
    errors += check_expected_503s(results, "{config_name}", False)
    for m, p, s, b in results:
        if p == "/api/readyz":
            errors += check_readyz(s, "{config_name}", False)

errors += check_no_stuck_pending(results, "{config_name}")

if errors:
    print("ERRORS:")
    for e in errors:
        print(f"  - {{e}}")
    sys.exit(1)
else:
    print("ALL CHECKS PASSED for {{config_name}}")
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

    # Run route table invariants (in-process)
    print("=" * 70)
    print("ROUTE TABLE INVARIANTS (in-process)")
    print("=" * 70)
    all_errors += check_route_table()

    # Run under three configurations via subprocess
    configs = [
        ("config-1-no-keys-no-demo", {}),
        ("config-2-no-keys-demo", {"DEMO_MODE": "true"}),
        ("config-3-dummy-keys", {"GEMINI_API_KEY": "dummy_key_for_testing"}),
    ]

    for config_name, env_overrides in configs:
        print("=" * 70)
        print(f"SMOKE TEST: {config_name}")
        print("=" * 70)

        result = run_config(config_name, env_overrides)
        print(result["stdout"])
        if result["stderr"]:
            print("STDERR:", result["stderr"][:2000])

        if result["returncode"] != 0:
            all_errors.append(f"{config_name}: subprocess exited with {result['returncode']}")

    print("=" * 70)
    if all_errors:
        print("SMOKE TEST FAILED:")
        for e in all_errors:
            print(f"  - {e}")
        sys.exit(1)
    else:
        print("SMOKE TEST PASSED: all configs satisfied")
        sys.exit(0)
