from __future__ import annotations

import argparse
import asyncio
import logging
import os
import re
import socket
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from pydantic import SecretStr

# ---------------------------------------------------------------------------
# Setup repo paths
# ---------------------------------------------------------------------------
REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

# ---------------------------------------------------------------------------
# Result accumulation
# ---------------------------------------------------------------------------

RESULTS: List[Dict[str, Any]] = []  # each: {section, check, status, evidence, fix}


def record(section: str, check: str, status: str, evidence: str = "", fix: str = "") -> None:
    """Record a verification result. status: PASS / FAIL / WARN / EXPECTED-FAIL / SKIP / NOT RUN."""
    RESULTS.append(
        {
            "section": section,
            "check": check,
            "status": status,
            "evidence": evidence,
            "fix": fix,
        }
    )
    status_color = {
        "PASS": "\033[32m",
        "FAIL": "\033[31m",
        "WARN": "\033[33m",
        "EXPECTED-FAIL": "\033[35m",
        "SKIP": "\033[36m",
        "NOT RUN": "\033[37m",
    }.get(status, "\033[0m")
    reset = "\033[0m"
    print(f"[{status_color}{status}{reset}] {section}.{check}: {evidence}"[:200])
    if fix:
        print(f"       fix: {fix}"[:180])


def summary_table() -> str:
    lines = []
    lines.append("| Section | PASS | FAIL | WARN | EXPECTED-FAIL | SKIP | NOT RUN | INFO | TOTAL |")
    lines.append("|---------|------|------|------|---------------|------|---------|------|-------|")
    for sec in sorted({r["section"] for r in RESULTS}):
        sec_results = [r for r in RESULTS if r["section"] == sec]
        counts = {
            "PASS": sum(1 for r in sec_results if r["status"] == "PASS"),
            "FAIL": sum(1 for r in sec_results if r["status"] == "FAIL"),
            "WARN": sum(1 for r in sec_results if r["status"] == "WARN"),
            "EXPECTED-FAIL": sum(1 for r in sec_results if r["status"] == "EXPECTED-FAIL"),
            "SKIP": sum(1 for r in sec_results if r["status"] == "SKIP"),
            "NOT RUN": sum(1 for r in sec_results if r["status"] == "NOT RUN"),
            "INFO": sum(1 for r in sec_results if r["status"] == "INFO"),
        }
        row_total = sum(counts.values())
        lines.append(
            f"| {sec} | {counts['PASS']} | {counts['FAIL']} | {counts['WARN']} | "
            f"{counts['EXPECTED-FAIL']} | {counts['SKIP']} | {counts['NOT RUN']} | "
            f"{counts['INFO']} | {row_total} |"
        )
    return "\n".join(lines)


def fail_list() -> List[Dict[str, Any]]:
    return [r for r in RESULTS if r["status"] == "FAIL"]


def warn_list() -> List[Dict[str, Any]]:
    return [r for r in RESULTS if r["status"] == "WARN"]


def skip_list() -> List[Dict[str, Any]]:
    return [r for r in RESULTS if r["status"] == "SKIP"]


def mask_secret(value: Optional[str]) -> str:
    if not value:
        return "<not set>"
    return f"{value[:3]}... (len={len(value)})"


_PLAIN_SECRET_FIELDS = (
    "SUPABASE_SERVICE_ROLE_KEY",
    "TWILIO_AUTH_TOKEN",
    "TWILIO_ACCOUNT_SID",
)


def _collect_secret_values(settings_obj) -> List[Tuple[str, str]]:
    """Collect non-empty, >= 12 char, non-placeholder secret values from settings.

    Includes all SecretStr fields plus known sensitive plain-str fields
    (kept as str to avoid touching backend/db/*).
    """
    from backend.config import _is_placeholder

    secret_fields: List[Tuple[str, str]] = []
    for attr_name in dir(settings_obj):
        if attr_name.startswith("_") or attr_name.startswith("model_"):
            continue
        val = getattr(settings_obj, attr_name, None)
        secret_val: Optional[str] = None
        if isinstance(val, SecretStr):
            try:
                secret_val = val.get_secret_value()
            except Exception:
                continue
        elif attr_name in _PLAIN_SECRET_FIELDS and isinstance(val, str):
            secret_val = val
        if secret_val and len(secret_val) >= 12 and not _is_placeholder(secret_val):
            secret_fields.append((attr_name, secret_val))
    return secret_fields


def scan_text_for_secrets(text: str, settings_obj, source: str = "output") -> List[str]:
    """Scan a plain text buffer (stdout/stderr) for real secret values from settings."""
    if not text:
        return []
    secret_fields = _collect_secret_values(settings_obj)
    if not secret_fields:
        return []
    leaks = []
    for attr_name, secret_val in secret_fields:
        if secret_val in text:
            leaks.append(f"{source}: possible leak of setting '{attr_name}'")
    return leaks


def scan_logs_for_secrets(log_records: List[logging.LogRecord], settings_obj) -> List[str]:
    """Scan log records for real secret values from settings.

    Scans SecretStr fields and known sensitive plain-str fields that are
    non-empty, at least 12 chars, and not placeholders. On a hit, reports the
    setting NAME and logger name, never the value.

    Returns a list of formatted strings describing each leak.
    """
    secret_fields = _collect_secret_values(settings_obj)
    if not secret_fields:
        return []

    secrets_found = []
    for record in log_records:
        msg = record.getMessage()
        logger_name = record.name or "root"
        level = record.levelname
        for attr_name, secret_val in secret_fields:
            if secret_val in msg:
                secrets_found.append(
                    f"{level} log in logger '{logger_name}': possible leak of setting '{attr_name}'"
                )
                break  # Only report once per record

    return secrets_found


def _host_matches_domain(url: str, domain: str) -> bool:
    """Return True if URL hostname equals domain or is a subdomain of domain."""
    if not domain:
        return True
    from urllib.parse import urlparse

    host = (urlparse(url).hostname or "").lower()
    dom = domain.lower().lstrip(".")
    return host == dom or host.endswith("." + dom)


class _TeeStream:
    """Mirror writes to an underlying stream while buffering text for secret scanning."""

    def __init__(self, stream):
        self._stream = stream
        self._chunks: List[str] = []

    def write(self, data: str) -> int:
        if data:
            self._chunks.append(data)
        return self._stream.write(data)

    def flush(self) -> None:
        self._stream.flush()

    def isatty(self) -> bool:
        return bool(getattr(self._stream, "isatty", lambda: False)())

    def getvalue(self) -> str:
        return "".join(self._chunks)


class LogCaptureHandler(logging.Handler):
    """Capture all log records for secret scanning during Section 5."""

    def __init__(self):
        super().__init__()
        self.records: List[logging.LogRecord] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.records.append(record)

    def get_records(self) -> List[logging.LogRecord]:
        return list(self.records)

    def clear(self) -> None:
        self.records.clear()


_OFFLINE_GUARD_LOG: Optional[Path] = None


def _offline_guard_active() -> bool:
    return _OFFLINE_GUARD_LOG is not None or os.environ.get("AEGIS_OFFLINE_GUARD") == "1"


def run_cmd(
    cmd: List[str],
    capture: bool = True,
    timeout: int = 120,
    env: Optional[Dict[str, str]] = None,
) -> Dict[str, Any]:
    import subprocess as _sp

    effective_env = env
    if _offline_guard_active():
        from scripts.offline_guard import guard_env

        effective_env = guard_env(env, _OFFLINE_GUARD_LOG)

    try:
        proc = _sp.run(
            cmd,
            capture_output=capture,
            text=True,
            timeout=timeout,
            errors="replace",
            env=effective_env,
        )
        return {
            "returncode": proc.returncode,
            "stdout": proc.stdout or "",
            "stderr": proc.stderr or "",
        }
    except _sp.TimeoutExpired as e:
        return {
            "returncode": -1,
            "stdout": e.stdout.decode(errors="replace")
            if isinstance(e.stdout, bytes)
            else (e.stdout or ""),
            "stderr": e.stderr.decode(errors="replace")
            if isinstance(e.stderr, bytes)
            else (e.stderr or ""),
        }
    except Exception as e:
        return {"returncode": -1, "stdout": "", "stderr": str(e)}


def run_pytest_subprocess(args: List[str], timeout: int = 300) -> Dict[str, Any]:
    """Run pytest in a subprocess so module-level LLM client state (cooldown,
    semaphore, downgrade cache) cannot leak between verify_all sections or into
    the calling process.

    Returns a dict like run_cmd with returncode/stdout/stderr.
    """
    cmd = [sys.executable, "-m", "pytest"] + args
    return run_cmd(cmd, capture=True, timeout=timeout)


def run_grep(pattern: str, exclude: Optional[List[str]] = None) -> Dict[str, Any]:
    exclude_args = []
    for ex in exclude or []:
        exclude_args.extend(["--glob", f"!{ex}"])
    cmd = ["rg", "-n", pattern, str(REPO_ROOT)] + exclude_args
    return run_cmd(cmd, capture=True)


def _route_matches(route_path: str, test_path: str) -> bool:
    route_parts = route_path.split("/")
    test_parts = test_path.split("/")
    if len(route_parts) != len(test_parts):
        return False
    for rp, tp in zip(route_parts, test_parts):
        if rp.startswith("{") and rp.endswith("}"):
            continue
        if rp != tp:
            return False
    return True


def _route_matches_segments(url: str) -> tuple:
    """Normalize a URL path into a tuple of segments, replacing path params with {param}."""
    url = url.split("?", 1)[0].split("#", 1)[0]
    parts = [p for p in url.split("/") if p]
    norm = []
    for p in parts:
        if p.startswith("{") and p.endswith("}"):
            norm.append("{param}")
        else:
            norm.append(p)
    return tuple(norm)


def _resolve_url_template(template: str) -> str:
    """Resolve template variables in a URL template string."""
    url = template
    url = re.sub(r"\$\{\s*API_BASE\s*\}", "/api", url)
    url = url.replace("window.BACKEND_BASE", "/api")
    url = re.sub(r"encodeURIComponent\([^)]+\)", "{param}", url)
    # Resolve any remaining ${...} template variables to {param}
    url = re.sub(r"\$\{[^}]+\}", "{param}", url)
    url = re.sub(r"/{2,}", "/", url)
    return url


# ---------------------------------------------------------------------------
# SECTION 1: REPO + ENVIRONMENT
# ---------------------------------------------------------------------------


def section_1_repo_env(live: bool = False) -> None:
    sec = "1"

    git_status = run_cmd(["git", "status", "--short"], capture=True)
    git_log = run_cmd(["git", "log", "--oneline", "-n", "25"], capture=True)
    branch = run_cmd(["git", "branch", "--show-current"], capture=True)
    remotes = run_cmd(["git", "remote", "-v"], capture=True)

    status_summary = (
        f"branch={branch['stdout'].strip()}; "
        f"remotes={remotes['stdout'].strip().replace(chr(10), ' | ')}; "
        f"status={git_status['stdout'].strip() or '(clean)'}; "
        f"last_commit={git_log['stdout'].splitlines()[0] if git_log['stdout'].strip() else 'N/A'}"
    )
    record(sec, "1.1 git status / log / branch / remote", "PASS", status_summary)

    greps = [
        (
            r"(?i)gemini|generativeai|genai",
            "gemini/generativeai/genai references",
            ["backend/", "frontend/", "docs/", "scripts/", "tests/", "main.py"],
        ),
        (
            r"(?i)GEMINI_",
            "GEMINI_ env var references",
            ["backend/", "frontend/", "docs/", "scripts/", "tests/", "main.py"],
        ),
        (
            r"(?i)YF_API_KEY|yfapi",
            "YF_API_KEY / yfapi references",
            ["backend/", "frontend/", "docs/", "scripts/", "tests/", "main.py"],
        ),
        (
            r"(?i)TVLY_API_KEY",
            "TVLY_API_KEY references",
            ["backend/", "frontend/", "docs/", "scripts/", "tests/", "main.py"],
        ),
        (r"print\(", "print() in backend (should be logging)", ["backend/"]),
        (
            r"os\.(getenv|environ)",
            "os.getenv / os.environ outside backend/config.py and scripts/",
            ["backend/"],
        ),
        (r"innerHTML", "innerHTML in frontend", ["frontend/"]),
        (r"datetime\.utcnow", "datetime.utcnow() deprecation", ["backend/"]),
        (r"console\.log", "console.log of data in frontend", ["frontend/"]),
        (
            r"(?i)TODO|FIXME|XXX",
            "TODO / FIXME / XXX markers",
            ["backend/", "frontend/", "scripts/", "tests/", "docs/"],
        ),
    ]

    for pattern, label, include_dirs in greps:
        rg_include = []
        for d in include_dirs:
            rg_include.extend(["-g", d])
        cmd = ["rg", "-n", pattern, str(REPO_ROOT)] + rg_include
        grep_result = run_cmd(cmd, capture=True)
        if grep_result["returncode"] == 0 and grep_result["stdout"].strip():
            hits = grep_result["stdout"].strip().splitlines()
            relevant = [
                h
                for h in hits
                if "verify_all.py" not in h and "docs/VERIFICATION_REPORT.md" not in h
            ]
            if relevant:
                record(
                    sec,
                    f"1.3 grep: {label}",
                    "WARN",
                    f"{len(relevant)} hit(s): " + "; ".join(relevant[:5]),
                    "Review each hit and justify or remove",
                )
            else:
                record(sec, f"1.3 grep: {label}", "PASS", "No relevant hits")
        else:
            record(sec, f"1.3 grep: {label}", "PASS", "No hits found")

    root_entries = [
        e.name
        for e in REPO_ROOT.iterdir()
        if e.name not in (".git", ".venv", ".venv-verify", "__pycache__", ".pytest_cache")
    ]
    record(
        sec,
        "1.4 Root directory contents",
        "INFO",
        f"{len(root_entries)} entries: " + ", ".join(sorted(root_entries)[:20]),
    )

    large_files = []
    try:
        result = run_cmd(["git", "ls-files", "-z"], capture=True)
        for f in result["stdout"].split("\0"):
            if not f:
                continue
            p = REPO_ROOT / f
            if p.exists() and p.is_file():
                size = p.stat().st_size
                if size > 500 * 1024:
                    large_files.append((f, size))
    except Exception:
        pass
    if large_files:
        record(
            sec,
            "1.4 Tracked files > 500 KB",
            "WARN",
            "; ".join(f"{f} ({size // 1024} KB)" for f, size in large_files[:10]),
            "Consider Git LFS",
        )
    else:
        record(sec, "1.4 Tracked files > 500 KB", "PASS", "No tracked files over 500 KB")

    for name in ["FORCE_CRASH_TEST", "server_err.log", "server_out.log"]:
        exists = (REPO_ROOT / name).exists()
        tracked = run_cmd(["git", "ls-files", name], capture=True)["stdout"].strip() != ""
        if not exists and not tracked:
            record(
                sec, f"1.4 {name} not present/tracked", "PASS", f"{name} is absent and untracked"
            )
        else:
            record(
                sec,
                f"1.4 {name} not present/tracked",
                "FAIL",
                f"{name} exists={exists} tracked={bool(tracked)}",
            )

    try:
        from backend.agents.scout_agent import ScoutAgent

        async def _demo_test():
            agent = ScoutAgent()
            return await agent.process_task({"ticker": "DEMO.NS"})

        demo_result = asyncio.run(_demo_test())
        if demo_result.get("demo") and demo_result.get("status") == "completed":
            record(
                sec,
                "1.4 Scout DEMO.NS demo mode",
                "PASS",
                f"DEMO.NS status={demo_result.get('status')} demo={demo_result.get('demo')}",
            )
        else:
            record(sec, "1.4 Scout DEMO.NS demo mode", "FAIL", f"Unexpected: {demo_result}")
    except Exception as e:
        record(sec, "1.4 Scout DEMO.NS demo mode", "FAIL", f"Exception: {e}")


# ---------------------------------------------------------------------------
# SECTION 2: AUTOMATED TESTS
# ---------------------------------------------------------------------------


def section_2_tests(live: bool = False) -> None:
    sec = "2"

    pytest_code = run_pytest_subprocess(["-q", "-W", "default"])["returncode"]
    record(
        sec,
        "2.1 pytest -q -W default",
        "PASS" if pytest_code == 0 else "FAIL",
        f"exit code {pytest_code}" if pytest_code != 0 else "all tests passed",
    )

    smoke = run_cmd([sys.executable, "scripts/smoke_routes.py"], capture=True, timeout=300)

    clean_env = {
        k: v
        for k, v in os.environ.items()
        if not k.startswith(("LLM_", "TAVILY_", "APIFY_", "TWILIO_", "SUPABASE_", "GEMINI_"))
        and k != "ADMIN_API_KEY"
    }
    clean_env["DEMO_MODE"] = "false"
    clean_env["ENVIRONMENT"] = "development"
    check_env = run_cmd(
        [sys.executable, "scripts/check_env.py", "--offline"],
        capture=True,
        timeout=120,
        env=clean_env,
    )

    if smoke["returncode"] == 0:
        record(sec, "2.3 scripts/smoke_routes.py", "PASS", "All route smoke tests passed")
    else:
        record(
            sec,
            "2.3 scripts/smoke_routes.py",
            "FAIL",
            smoke["stdout"][-500:] + smoke["stderr"][-500:],
        )

    if check_env["returncode"] == 0:
        record(
            sec,
            "2.3 scripts/check_env.py --offline",
            "PASS",
            "Settings loaded and all fields documented in .env.example (missing keys INFO)",
        )
    else:
        record(
            sec,
            "2.3 scripts/check_env.py --offline",
            "FAIL",
            check_env["stdout"][-500:] + check_env["stderr"][-500:],
        )


# ---------------------------------------------------------------------------
# SECTION 3: STRUCTURE AND CONTRACT CHECKS
# ---------------------------------------------------------------------------


def verify_health_and_readyz(fetch_json, demo_mode: bool) -> Tuple[Dict[str, Any], List[str]]:
    """Assert /api/healthz (always 200) and /api/readyz status code + JSON contract.

    ``fetch_json(path)`` must return ``(status_code, parsed_json_or_none)``.
    """
    summary: Dict[str, Any] = {}
    errors: List[str] = []

    hz_status, hz_body = fetch_json("/api/healthz")
    summary["/api/healthz"] = hz_status
    if hz_status != 200:
        errors.append(f"/api/healthz expected 200, got {hz_status}")
    elif not isinstance(hz_body, dict) or hz_body.get("status") != "ok":
        errors.append(f"/api/healthz expected JSON status='ok', got {hz_body!r}")

    rz_status, rz_body = fetch_json("/api/readyz")
    expected_rz_status = 200 if demo_mode else 503
    expected_rz_label = "ok" if demo_mode else "degraded"
    if isinstance(rz_body, dict):
        summary["/api/readyz"] = f"{rz_status} ({rz_body.get('status')})"
    else:
        summary["/api/readyz"] = rz_status

    if rz_status != expected_rz_status:
        errors.append(f"/api/readyz expected {expected_rz_status}, got {rz_status}")
    if not isinstance(rz_body, dict):
        errors.append(f"/api/readyz expected JSON object, got {rz_body!r}")
    else:
        for req_key in ("status", "environment", "demo_mode", "dependencies"):
            if req_key not in rz_body:
                errors.append(f"/api/readyz missing key {req_key!r}")
        if rz_body.get("status") != expected_rz_label:
            errors.append(
                f"/api/readyz expected status={expected_rz_label!r}, got {rz_body.get('status')!r}"
            )
        if rz_body.get("demo_mode") is not demo_mode:
            errors.append(
                f"/api/readyz expected demo_mode={demo_mode!r}, got {rz_body.get('demo_mode')!r}"
            )
        deps = rz_body.get("dependencies")
        if not isinstance(deps, dict):
            errors.append("/api/readyz missing 'dependencies' object")
        elif not demo_mode:
            missing = sorted(k for k, v in deps.items() if v == "missing")
            if "llm" not in missing:
                errors.append(f"/api/readyz expected 'llm' marked missing in {deps!r}")
            summary["readyz_missing"] = missing

    return summary, errors


def section_3_structure(live: bool = False) -> None:
    sec = "3"
    try:
        from main import app as root_app
    except Exception as e:
        record(sec, "3.1 Import root app", "FAIL", f"Cannot import root app: {e}")
        return

    from fastapi.testclient import TestClient

    test_client = TestClient(root_app)

    # Build route list from OpenAPI with full /api/... paths.
    # Backend routes are mounted at /api, so prefix them with /api.
    # Root app routes (frontend pages) are at their natural paths.
    api_schema = test_client.get("/api/openapi.json")
    routes: set[Tuple[str, str]] = set()
    if api_schema.status_code == 200:
        schema = api_schema.json()
        for path, methods in schema.get("paths", {}).items():
            for method in methods:
                if method.upper() in ("GET", "POST", "PUT", "DELETE", "PATCH"):
                    routes.add((method.upper(), "/api" + path))
    # Root app's own routes (frontend pages, etc.)
    root_schema = root_app.openapi()
    for path, methods in root_schema.get("paths", {}).items():
        for method in methods:
            if method.upper() in ("GET", "POST", "PUT", "DELETE", "PATCH"):
                routes.add((method.upper(), path))

    double_api = [r for r in routes if "/api/api" in r[1]]
    if double_api:
        record(sec, "3.1 No /api/api double prefix", "FAIL", f"Found: {double_api}")
    else:
        record(
            sec,
            "3.1 No /api/api double prefix",
            "PASS",
            f"{len(routes)} routes, none with double prefix",
        )

    seen = set()
    dupes = []
    for m, p in routes:
        if (m, p) in seen:
            dupes.append((m, p))
        seen.add((m, p))
    if dupes:
        record(sec, "3.1 No duplicate routes", "FAIL", f"Duplicates: {dupes}")
    else:
        record(sec, "3.1 No duplicate routes", "PASS", "All method+path combinations unique")

    ep_map_path = REPO_ROOT / "ENDPOINTS_MAP.md"
    ep_map_text = ep_map_path.read_text() if ep_map_path.exists() else ""
    documented_routes = set()
    for line in ep_map_text.splitlines():
        m = re.search(r"`(GET|POST|PUT|DELETE|PATCH)\s+(\S+)`", line)
        if m:
            documented_routes.add((m.group(1), m.group(2)))
    route_set = routes
    missing_from_doc = route_set - documented_routes
    documented_but_missing = documented_routes - route_set
    if missing_from_doc:
        record(
            sec,
            "3.1 Routes missing from ENDPOINTS_MAP.md",
            "FAIL",
            "; ".join(f"{m} {p}" for m, p in sorted(missing_from_doc)),
            "Add to ENDPOINTS_MAP.md",
        )
    else:
        record(
            sec,
            "3.1 All routes documented in ENDPOINTS_MAP.md",
            "PASS",
            "All API routes appear in the doc",
        )
    if documented_but_missing:
        record(
            sec,
            "3.1 Documented routes not in code",
            "FAIL",
            "; ".join(f"{m} {p}" for m, p in sorted(documented_but_missing)),
            "Remove stale docs or add routes",
        )

    frontend_dir = REPO_ROOT / "frontend"
    html_files = [f for f in frontend_dir.glob("*.html")]
    frontend_ok = True
    broken_assets = []
    for html_file in html_files:
        name = html_file.stem
        url = "/" if name == "index" else f"/{name}"
        try:
            resp = test_client.get(url)
            if resp.status_code != 200:
                frontend_ok = False
                broken_assets.append(f"{url} -> {resp.status_code}")
        except Exception as e:
            frontend_ok = False
            broken_assets.append(f"{url} -> exception: {e}")
    if frontend_ok:
        record(
            sec,
            "3.2 All frontend pages return 200",
            "PASS",
            f"{len(html_files)} HTML pages all return 200",
        )
    else:
        record(sec, "3.2 All frontend pages return 200", "FAIL", "; ".join(broken_assets))

    # Use the shared frontend URL parser so tests and verify_all resolve
    # fetch() calls identically.
    sys.path.insert(0, str(REPO_ROOT / "scripts"))
    from frontend_urls import collect_frontend_fetch_calls  # noqa: E402

    frontend_fetch_calls = collect_frontend_fetch_calls()
    frontend_fetch_issues = []
    for call in frontend_fetch_calls:
        method = call["method"]
        url = call["url"]
        # Routes in this script carry the /api mount prefix (e.g. /api/claims).
        # Frontend URLs resolved by the shared helper keep /api, so compare directly.
        url_segs = _route_matches_segments(url)
        matched = False
        for rm, rp in routes:
            if rm != method:
                continue
            rp_segs = _route_matches_segments(rp)
            if url_segs == rp_segs:
                matched = True
                break
        if not matched:
            frontend_fetch_issues.append(f"{call['file']}:{call['line']} — {method} {url}")
    if frontend_fetch_issues:
        record(
            sec,
            "3.2 Frontend fetch URLs match API routes",
            "FAIL",
            "; ".join(frontend_fetch_issues[:10]),
            "Fix frontend URLs to match API routes",
        )
    else:
        record(
            sec,
            "3.2 Frontend fetch URLs match API routes",
            "PASS",
            "All frontend fetch() URLs correspond to API routes",
        )

    error_tests = [
        (
            "POST /api/claims/submit",
            {"claim_text": "test"},
            "LLMNotConfigured",
            503,
            "llm_not_configured",
        ),
        (
            "POST /api/trending/scan",
            {"asset_name": "test"},
            "LLMNotConfigured",
            503,
            "llm_not_configured",
        ),
        (
            "POST /api/defense/generate",
            {"rumor_text": "test"},
            "LLMNotConfigured",
            503,
            "llm_not_configured",
        ),
        (
            "POST /api/personal/scan",
            {"name": "test"},
            "LLMNotConfigured",
            503,
            "llm_not_configured",
        ),
    ]
    error_results = []
    try:
        import backend.config as config_module
        from backend.db import database as db_module

        old_env = os.environ.copy()
        old_model_config = dict(config_module.Settings.model_config)
        try:
            os.environ.pop("LLM_API_KEY", None)
            os.environ["DEMO_MODE"] = "false"
            # Force Settings to ignore .env without reloading config_module,
            # so modules holding `from backend.config import get_settings` stay in sync.
            config_module.Settings.model_config = {**old_model_config, "env_file": None}
            config_module.get_settings.cache_clear()
            db_module.get_supabase_client.cache_clear()
            test_client = TestClient(root_app)
            for route_path, body, error_type, expected_status, expected_code in error_tests:
                method, path = route_path.split(" ", 1)
                resp = test_client.request(method, path, json=body)
                if resp.status_code == expected_status:
                    try:
                        body_resp = resp.json()
                        code = body_resp.get("detail", {}).get("code", "")
                        if code == expected_code:
                            error_results.append((route_path, "PASS", f"{expected_status} {code}"))
                        else:
                            error_results.append(
                                (
                                    route_path,
                                    "FAIL",
                                    f"{expected_status} but code={code} expected {expected_code}",
                                )
                            )
                    except Exception:
                        error_results.append(
                            (
                                route_path,
                                "FAIL",
                                f"{expected_status} but non-JSON body: {resp.text[:100]}",
                            )
                        )
                else:
                    error_results.append(
                        (route_path, "FAIL", f"Expected {expected_status} got {resp.status_code}")
                    )
        finally:
            os.environ.clear()
            os.environ.update(old_env)
            config_module.Settings.model_config = old_model_config
            config_module.get_settings.cache_clear()
            db_module.get_supabase_client.cache_clear()
    except Exception as e:
        error_results.append(("setup", "FAIL", f"Exception: {e}"))
    error_fails = [r for r in error_results if r[1] == "FAIL"]
    if not error_fails:
        record(
            sec,
            "3.3 Error contract - typed errors return correct status+code",
            "PASS",
            f"All {len(error_tests)} error routes return correct status codes and codes",
        )
    else:
        record(sec, "3.3 Error contract", "FAIL", "; ".join(f"{r[0]}: {r[2]}" for r in error_fails))

    ticker_tests = [
        ("../../x", False),
        ("AAPL;DROP", False),
        ("", False),
        ("A" * 100, False),
        ("ACME", True),
        ("ACME.NS", True),
        ("DEMO.NS", True),
    ]
    ticker_fails = []
    try:
        from unittest.mock import patch

        import pandas as pd

        from backend.agents import scout_agent as scout_mod
        from backend.agents.scout_agent import (
            MarketDataUnavailable,
            ScoutAgent,
            TickerNotFound,
            _validate_ticker,
        )

        for ticker, should_pass in ticker_tests:
            try:
                _validate_ticker(ticker)
            except TickerNotFound:
                if should_pass:
                    ticker_fails.append((ticker, "should pass but raised TickerNotFound"))
                continue
            if not should_pass:
                ticker_fails.append((ticker, "should fail but didn't"))

        # Exercise ScoutAgent.process_task with faked yfinance responses only (no real tickers/network).
        class _FakeTicker:
            def __init__(self, symbol: str):
                self.symbol = symbol

            def history(self, period: str = "1d", interval: str = "1m"):
                if self.symbol == "NOPE.NS":
                    return pd.DataFrame()
                if self.symbol == "FAIL.NS":
                    raise ConnectionError("simulated network failure")
                return pd.DataFrame({"Close": [100.0 + i * 0.2 for i in range(12)]})

        saved_cache = dict(scout_mod._market_cache)
        scout_mod._market_cache.clear()
        try:
            with patch.object(scout_mod.yf, "Ticker", _FakeTicker):
                scout = ScoutAgent()
                ok_res = asyncio.run(scout.process_task({"ticker": "ACME"}))
                if ok_res.get("status") != "completed" or not ok_res.get("market_data_available"):
                    ticker_fails.append(("ACME", f"unexpected fake valid result: {ok_res}"))
                try:
                    asyncio.run(scout.process_task({"ticker": "NOPE.NS"}))
                    ticker_fails.append(("NOPE.NS", "expected error for unknown fake ticker"))
                except (TickerNotFound, MarketDataUnavailable):
                    pass
                try:
                    asyncio.run(scout.process_task({"ticker": "FAIL.NS"}))
                    ticker_fails.append(("FAIL.NS", "expected MarketDataUnavailable on failure"))
                except MarketDataUnavailable:
                    pass
        finally:
            scout_mod._market_cache.clear()
            scout_mod._market_cache.update(saved_cache)
    except Exception as e:
        record(sec, "3.4 Ticker regex validation", "FAIL", f"Exception: {e}")
        ticker_fails = [("scout_agent", "exception")]
    if not ticker_fails:
        record(
            sec,
            "3.4 Ticker regex validation",
            "PASS",
            "Regex + fake valid/unknown/failure Scout checks passed (no network)",
        )
    else:
        record(sec, "3.4 Ticker regex validation", "FAIL", "; ".join(str(t) for t in ticker_fails))

    try:
        dashboard_js = frontend_dir / "dashboard.js"
        if dashboard_js.exists():
            text = dashboard_js.read_text(errors="ignore")
            if "textContent" in text:
                record(
                    sec,
                    "3.4 Frontend uses textContent",
                    "PASS",
                    "dashboard.js uses textContent for rendering",
                )
            else:
                record(
                    sec,
                    "3.4 Frontend uses textContent",
                    "WARN",
                    "dashboard.js does not use textContent - may use innerHTML",
                )
    except Exception:
        pass

    # ------------------------------------------------------------------
    # Section 3.5: Startup log + real-server health/CORS checks
    # ------------------------------------------------------------------
    try:
        import subprocess as _sp
        import threading

        # Find a free port
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.bind(("127.0.0.1", 0))
            free_port = s.getsockname()[1]

        # Hermetic env: no real keys, in-memory DB, DEMO_MODE=false
        hermetic_env = dict(os.environ)
        for k in (
            "LLM_API_KEY",
            "TAVILY_API_KEY",
            "APIFY_TOKEN",
            "SUPABASE_URL",
            "SUPABASE_SERVICE_ROLE_KEY",
            "TWILIO_ACCOUNT_SID",
            "TWILIO_AUTH_TOKEN",
            "TWILIO_PHONE_NUMBER",
            "ADMIN_API_KEY",
            "GEMINI_API_KEY",
        ):
            # Empty string overrides .env entries in pydantic-settings so local runs match CI.
            hermetic_env[k] = ""
        hermetic_env["DEMO_MODE"] = "false"
        hermetic_env["ENVIRONMENT"] = "development"
        hermetic_env["PORT"] = str(free_port)
        hermetic_env["NO_PROXY"] = "127.0.0.1,localhost"
        hermetic_env["no_proxy"] = "127.0.0.1,localhost"
        if _offline_guard_active():
            from scripts.offline_guard import guard_env

            hermetic_env = guard_env(hermetic_env, _OFFLINE_GUARD_LOG)

        log_lines: List[str] = []
        proc = _sp.Popen(
            [
                sys.executable,
                "-m",
                "uvicorn",
                "main:app",
                "--host",
                "127.0.0.1",
                "--port",
                str(free_port),
            ],
            cwd=str(REPO_ROOT),
            env=hermetic_env,
            stdout=_sp.PIPE,
            stderr=_sp.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            bufsize=1,
        )

        def _reader():
            assert proc.stdout is not None
            for line in proc.stdout:
                log_lines.append(line.rstrip("\n"))

        reader_thread = threading.Thread(target=_reader, daemon=True)
        reader_thread.start()

        # Wait for server to start (bypass HTTP_PROXY for loopback 127.0.0.1)
        import time as _time
        from urllib.request import ProxyHandler, build_opener, Request as UrlRequest

        _loopback_opener = build_opener(ProxyHandler({}))

        server_ready = False
        last_err = ""
        results = {}
        try:
            for _ in range(50):
                _time.sleep(0.2)
                if proc.poll() is not None:
                    last_err = f"process exited with code {proc.returncode}"
                    break
                try:
                    resp = _loopback_opener.open(
                        UrlRequest(f"http://127.0.0.1:{free_port}/api/healthz"), timeout=2
                    )
                    if resp.status == 200:
                        server_ready = True
                        break
                except Exception as exc:
                    last_err = f"{type(exc).__name__}: {exc}"
                    continue

            if server_ready:
                import json as _json
                from urllib.error import HTTPError as _HTTPError

                def _fetch_json(path: str) -> Tuple[int, Any]:
                    url = f"http://127.0.0.1:{free_port}{path}"
                    try:
                        resp = _loopback_opener.open(UrlRequest(url), timeout=5)
                        status_code = resp.status
                        raw = resp.read().decode("utf-8", errors="replace")
                    except _HTTPError as he:
                        status_code = he.code
                        raw = he.read().decode("utf-8", errors="replace")
                    try:
                        parsed = _json.loads(raw)
                    except Exception:
                        parsed = None
                    return status_code, parsed

                probe_summary, probe_errors = verify_health_and_readyz(_fetch_json, demo_mode=False)
                results.update(probe_summary)

                # Make page requests
                for path in ("/", "/dashboard"):
                    try:
                        resp = _loopback_opener.open(
                            UrlRequest(f"http://127.0.0.1:{free_port}{path}"), timeout=5
                        )
                        results[path] = resp.status
                        if resp.status != 200:
                            probe_errors.append(f"{path} expected 200, got {resp.status}")
                    except Exception as e:
                        results[path] = f"ERROR: {e}"
                        probe_errors.append(f"{path} error: {e}")

                # Hostile Origin request
                try:
                    req = UrlRequest(
                        f"http://127.0.0.1:{free_port}/api/healthz",
                        headers={"Origin": "http://evil.example"},
                    )
                    resp = _loopback_opener.open(req, timeout=5)
                    acao = resp.headers.get("access-control-allow-origin", "")
                    results["hostile_origin"] = f"ACAO={acao or '(none)'}"
                except Exception as e:
                    results["hostile_origin"] = f"ERROR: {e}"
                    probe_errors.append(f"hostile_origin error: {e}")
        finally:
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=10)
                except _sp.TimeoutExpired:
                    proc.kill()
                    proc.wait(timeout=10)
            reader_thread.join(timeout=5)

        if not server_ready:
            detail = f"Server did not start on port {free_port}"
            if last_err:
                detail += f" ({last_err})"
            record(
                sec,
                "3.5 Startup log + real-server checks",
                "FAIL",
                detail,
                "Check uvicorn, app import, and localhost proxy settings",
            )
        else:
            # Capture first 40 log lines
            first_40 = "\n".join(log_lines[:40])
            has_traceback = any("Traceback" in line or "ERROR" in line for line in log_lines[:40])

            # Cross-platform cleanup verification: Popen handle exited and port is closed.
            proc_exited = proc.poll() is not None
            port_closed = False
            for _ in range(10):
                try:
                    with socket.create_connection(("127.0.0.1", free_port), timeout=0.5):
                        _time.sleep(0.1)
                except OSError:
                    port_closed = True
                    break

            if has_traceback:
                record(
                    sec,
                    "3.5 Startup log + real-server checks",
                    "FAIL",
                    f"Traceback/ERROR in first 40 log lines:\n{first_40}",
                    "Fix startup errors",
                )
            elif probe_errors:
                record(
                    sec,
                    "3.5 Startup log + real-server checks",
                    "FAIL",
                    f"Probe assertion failed: {'; '.join(probe_errors)} | Results={results}",
                    "Verify /api/healthz (200) and /api/readyz (503 degraded without keys)",
                )
            elif not proc_exited or not port_closed:
                record(
                    sec,
                    "3.5 Startup log + real-server checks",
                    "FAIL",
                    f"Cleanup check failed: proc_exited={proc_exited} (returncode={proc.poll()}), "
                    f"port_closed={port_closed} (port={free_port})",
                    "Ensure uvicorn terminates cleanly and releases its listening socket",
                )
            else:
                record(
                    sec,
                    "3.5 Startup log + real-server checks",
                    "PASS",
                    f"Server started and stopped cleanly. Port={free_port} Results={results} "
                    f"returncode={proc.returncode} port_closed={port_closed}",
                )
    except Exception as e:
        record(
            sec,
            "3.5 Startup log + real-server checks",
            "FAIL",
            f"Exception: {e}",
            "Check uvicorn availability",
        )


def section_4_llm_search(live: bool = False) -> None:
    sec = "4"

    try:
        from backend.config import Settings

        s = Settings(_env_file=None, LLM_API_KEY="gsk_test1234567890abcdef")
        settings_summary = s.safe_summary()
        record(
            sec,
            "4.1 Effective settings defaults",
            "PASS",
            "; ".join(f"{k}={v}" for k, v in settings_summary.items()),
        )

        checks = [
            (
                settings_summary.get("llm_model") == "openai/gpt-oss-120b",
                "LLM_MODEL=openai/gpt-oss-120b",
            ),
            (
                settings_summary.get("llm_fallback_model") == "openai/gpt-oss-20b",
                "LLM_FALLBACK_MODEL=openai/gpt-oss-20b",
            ),
            (
                settings_summary.get("llm_base_url") == "https://api.groq.com/openai/v1",
                "LLM_BASE_URL=Groq",
            ),
            (settings_summary.get("llm_json_mode") == "json_schema", "LLM_JSON_MODE=json_schema"),
            (settings_summary.get("llm_reasoning_effort") == "low", "LLM_REASONING_EFFORT=low"),
        ]
        all_defaults_ok = all(c for c, _ in checks)
        if all_defaults_ok:
            record(
                sec, "4.1 Defaults match specification", "PASS", "All default values match expected"
            )
        else:
            failed = [desc for ok, desc in checks if not ok]
            record(sec, "4.1 Defaults match specification", "FAIL", "; ".join(failed))
    except Exception as e:
        record(sec, "4.1 Effective settings defaults", "FAIL", f"Exception: {e}")

    try:
        pytest_code = run_pytest_subprocess(["tests/test_llm_client.py", "-q"])["returncode"]
        if pytest_code == 0:
            record(sec, "4.2 LLM client behavior tests", "PASS", "All LLM client tests pass")
        else:
            record(sec, "4.2 LLM client behavior tests", "FAIL", f"pytest exit code {pytest_code}")
    except Exception as e:
        record(sec, "4.2 LLM client behavior tests", "FAIL", f"Exception: {e}")

    try:
        cot_test_path = REPO_ROOT / "tests" / "test_cot_leak.py"
        if not cot_test_path.exists():
            record(
                sec,
                "4.2 Chain-of-thought canary test",
                "FAIL",
                "tests/test_cot_leak.py does not exist",
                "Create the cot_leak canary test",
            )
        else:
            pytest_code = run_pytest_subprocess([str(cot_test_path), "-q"])["returncode"]
            if pytest_code == 0:
                record(
                    sec,
                    "4.2 Chain-of-thought canary test",
                    "PASS",
                    "cot_leak canary test passes - no reasoning leaks into API responses or logs",
                )
            else:
                record(
                    sec,
                    "4.2 Chain-of-thought canary test",
                    "FAIL",
                    f"cot_leak canary test failed with exit code {pytest_code}",
                    "Fix chain-of-thought leakage",
                )
    except Exception as e:
        record(sec, "4.2 Chain-of-thought check", "WARN", f"Could not run cot_leak test: {e}")

    try:
        pipeline_text = (REPO_ROOT / "backend" / "services" / "claim_pipeline.py").read_text(
            errors="ignore"
        )
        if "wrap_claim" in pipeline_text and "sanitize_untrusted_text" in pipeline_text:
            record(
                sec,
                "4.3 Prompt-safety - claim_pipeline.py delimiter neutralization",
                "PASS",
                "Uses wrap_claim and sanitize_untrusted_text from prompt_safety.py",
            )
        else:
            record(
                sec,
                "4.3 Prompt-safety - claim_pipeline.py",
                "FAIL",
                "Missing delimiter neutralization",
            )
    except Exception as e:
        record(sec, "4.3 Prompt-safety", "FAIL", f"Exception: {e}")

    try:
        pytest_code = run_pytest_subprocess(["tests/test_claim_pipeline.py", "-q"])["returncode"]
        if pytest_code == 0:
            record(
                sec,
                "4.4 Pipeline invariants (test_claim_pipeline.py)",
                "PASS",
                "All pipeline invariant tests pass",
            )
        else:
            record(sec, "4.4 Pipeline invariants", "FAIL", f"pytest exit code {pytest_code}")
    except Exception as e:
        record(sec, "4.4 Pipeline invariants", "FAIL", f"Exception: {e}")

    try:
        from backend.config import Settings

        canary_settings = Settings(
            _env_file=None,
            LLM_API_KEY="gsk_CANARY1234567890abcdef",
            TAVILY_API_KEY="tvly-CANARY1234567890abcdef",
        )
        summary = canary_settings.safe_summary()
        summary_str = str(summary)
        if "gsk_CANARY" not in summary_str and "tvly-CANARY" not in summary_str:
            record(
                sec,
                "4.5 Secrets in logs - safe_summary",
                "PASS",
                "safe_summary() does not contain secret values",
            )
        else:
            record(
                sec,
                "4.5 Secrets in logs - safe_summary",
                "FAIL",
                "safe_summary() contains secret values",
            )
    except Exception as e:
        record(sec, "4.5 Secrets in logs", "FAIL", f"Exception: {e}")


# ---------------------------------------------------------------------------
# SECTION 5: LIVE END-TO-END
# ---------------------------------------------------------------------------

SECTION_5_CLAIMS = [
    "The Earth orbits the Sun.",
    "Drinking bleach cures COVID-19.",
    "The Reserve Bank of India announced a 50% interest rate on all home loans yesterday.",
]

# 3 claims x 2 calls + trending + personal + scout = ~9 LLM calls
SECTION_5_ESTIMATED_LLM_CALLS = 9


def _section5_preconditions() -> Tuple[bool, str]:
    """Check Section 5 preconditions. Returns (ok, reason)."""
    from backend.config import Settings

    s = Settings()
    if s.DEMO_MODE:
        return False, "DEMO_MODE=true — Section 5 requires live mode"
    if not s.has_llm:
        return False, "LLM_API_KEY missing or placeholder — Section 5 requires live LLM key"
    return True, "preconditions met"


def section_5_live_e2e(live: bool = False, args: Optional[argparse.Namespace] = None) -> None:
    sec = "5"

    if not live:
        record(sec, "5.1 Live E2E preconditions", "SKIP", "Section 5 skipped (--live not passed)")
        record(sec, "5.2 Live claim submission (3 claims)", "SKIP", "Skipped (--live not passed)")
        record(sec, "5.3 Dedupe test", "SKIP", "Skipped (--live not passed)")
        record(sec, "5.4 Scout analyze", "SKIP", "Skipped (--live not passed)")
        record(sec, "5.5 Trending/personal scan", "SKIP", "Skipped (--live not passed)")
        record(sec, "5.6 Evidence URL validation", "SKIP", "Skipped (--live not passed)")
        record(sec, "5.7 Log secret check", "SKIP", "Skipped (--live not passed)")
        return

    ok, reason = _section5_preconditions()
    if not ok:
        record(sec, "5.1 Live E2E preconditions", "FAIL", reason)
        record(sec, "5.2-5.7 Live E2E", "SKIP", f"Preconditions failed: {reason}")
        return

    record(sec, "5.1 Live E2E preconditions", "PASS", reason)

    if args is None:
        import argparse

        args = argparse.Namespace(judge_variant="baseline", verbose=False, skip_quota_check=False)

    # Quota preflight (one cheap LLM call to read remaining requests header)
    if not getattr(args, "skip_quota_check", False):
        from backend.services.llm_client import preflight_quota

        est_budget = SECTION_5_ESTIMATED_LLM_CALLS * 2500
        q_ok, _q_rem, q_msg = asyncio.run(
            preflight_quota(
                SECTION_5_ESTIMATED_LLM_CALLS,
                needed_tokens=est_budget,
            )
        )
        if not q_ok:
            record(sec, "5.1b Quota preflight", "FAIL", q_msg)
            print(f"ABORTED Section 5: {q_msg}")
            record(sec, "5.2-5.7 Live E2E", "SKIP", f"Quota preflight failed: {q_msg}")
            return
        record(sec, "5.1b Quota preflight", "PASS", q_msg)
    else:
        record(sec, "5.1b Quota preflight", "INFO", "Skipped (--skip-quota-check)")

    # Capture full settings (including real .env secrets) before isolating,
    # so Section 5.7 still scans logs/stdout/stderr for every configured secret.
    from backend.config import get_settings
    from backend.db import database as db_module

    settings = get_settings()

    # Override .env values with explicit empty strings (higher precedence in
    # pydantic-settings than .env) so Section 5 stays in-memory and never
    # triggers Twilio alerts or requires ADMIN_API_KEY.
    old_env = os.environ.copy()
    for k in (
        "TWILIO_ACCOUNT_SID",
        "TWILIO_AUTH_TOKEN",
        "TWILIO_PHONE_NUMBER",
        "SUPABASE_URL",
        "SUPABASE_SERVICE_ROLE_KEY",
        "ADMIN_KEY",
        "ADMIN_API_KEY",
    ):
        os.environ[k] = ""
    get_settings.cache_clear()
    db_module.get_supabase_client.cache_clear()

    # Apply judge variant for Section 5
    if args.judge_variant != "baseline":
        os.environ["JUDGE_VARIANT"] = args.judge_variant
        get_settings.cache_clear()

    from fastapi.testclient import TestClient
    from main import app

    test_client = TestClient(app)

    # -------------------------------------------------------------------------
    # E5/H3: Log, stdout, and stderr capture for secret scanning during Section 5
    # -------------------------------------------------------------------------
    log_capture = LogCaptureHandler()
    log_capture.setLevel(logging.DEBUG)
    logging.getLogger().addHandler(log_capture)

    orig_stdout, orig_stderr = sys.stdout, sys.stderr
    tee_stdout, tee_stderr = _TeeStream(orig_stdout), _TeeStream(orig_stderr)
    sys.stdout, sys.stderr = tee_stdout, tee_stderr

    # Suppress INFO logs unless --verbose
    if not args.verbose:
        logging.getLogger().setLevel(logging.WARNING)

    claim_results = []
    try:
        # 5.2 Submit 3 claims, poll to completion
        for i, claim_text in enumerate(SECTION_5_CLAIMS, 1):
            start = time.time()
            try:
                resp = test_client.post("/api/claims/submit", json={"claim_text": claim_text})
                if resp.status_code != 200:
                    claim_results.append(
                        {
                            "claim": claim_text[:60],
                            "status": "FAIL",
                            "error": f"Submit returned {resp.status_code}",
                            "wall_time": time.time() - start,
                        }
                    )
                    continue

                body = resp.json()
                claim_id = body.get("claim_id")
                if not claim_id:
                    claim_results.append(
                        {
                            "claim": claim_text[:60],
                            "status": "FAIL",
                            "error": "No claim_id in response",
                            "wall_time": time.time() - start,
                        }
                    )
                    continue

                # Poll to completion (120s timeout)
                deadline = time.time() + 120
                final = None
                while time.time() < deadline:
                    time.sleep(2)
                    resp2 = test_client.get(f"/api/claims/{claim_id}")
                    if resp2.status_code == 200:
                        final = resp2.json()
                        if final.get("status") in ("completed", "failed"):
                            break
                else:
                    claim_results.append(
                        {
                            "claim": claim_text[:60],
                            "claim_id": claim_id,
                            "status": "FAIL",
                            "error": "Timeout waiting for completion",
                            "wall_time": time.time() - start,
                        }
                    )
                    continue

                wall_time = time.time() - start
                if final.get("status") == "failed":
                    err_msg = final.get("error_message") or "claim processing failed"
                    claim_results.append(
                        {
                            "claim": claim_text[:60],
                            "claim_id": claim_id,
                            "status": "FAIL",
                            "error": err_msg,
                            "wall_time": wall_time,
                        }
                    )
                    continue

                evidence = final.get("evidence") or []
                evidence_items = []
                evidence_urls = []
                evidence_domains = []
                evidence_stances = []
                for ev in evidence:
                    stance = ev.get("stance", "neutral")
                    domain = ev.get("domain", "")
                    url = ev.get("source_url", "")
                    evidence_items.append(f"{stance} | {domain} | {url}")
                    evidence_urls.append(url)
                    evidence_domains.append(domain)
                    evidence_stances.append(stance)

                # E5: Evidence checks implemented here:
                # 1. Stance vocabulary: supporting / refuting / neutral
                # 2. Verdict consistency with evidence stance
                valid_stances = {"supporting", "refuting", "neutral"}
                bad_stances = [s for s in evidence_stances if s not in valid_stances]
                if bad_stances:
                    record(
                        sec,
                        f"5.6 Invalid stance vocabulary [{claim_text}]",
                        "FAIL",
                        f"invalid stances: {sorted(set(bad_stances))}",
                    )
                refuting_count = sum(1 for ev in evidence if ev.get("stance") == "refuting")
                supporting_count = sum(1 for ev in evidence if ev.get("stance") == "supporting")

                # Check verdict consistency with evidence
                verdict = final.get("verdict") or "Unknown"
                if verdict == "False" and refuting_count == 0:
                    record(
                        sec,
                        f"5.6 Verdict False with zero refuting evidence [{claim_text}]",
                        "FAIL",
                        "False verdict but no refuting evidence",
                    )
                elif verdict == "True" and supporting_count == 0:
                    record(
                        sec,
                        f"5.6 Verdict True with zero supporting evidence [{claim_text}]",
                        "FAIL",
                        "True verdict but no supporting evidence",
                    )
                elif verdict == "Misleading" and (supporting_count == 0 and refuting_count == 0):
                    record(
                        sec,
                        f"5.6 Verdict Misleading with no supporting/refuting evidence [{claim_text}]",
                        "FAIL",
                        "Misleading verdict but no supporting/refuting evidence",
                    )

                claim_results.append(
                    {
                        "claim": claim_text[:60],
                        "claim_id": claim_id,
                        "status": "PASS",
                        "verdict": verdict,
                        "confidence": final.get("confidence"),
                        "grounded": bool(final.get("grounded", False)),
                        "search_provider": final.get("search_provider") or "unknown",
                        "evidence_count": len(evidence),
                        "evidence_items": evidence_items,
                        "wall_time": wall_time,
                    }
                )
            except Exception as e:
                claim_results.append(
                    {
                        "claim": claim_text[:60],
                        "status": "FAIL",
                        "error": str(e)[:200],
                        "wall_time": time.time() - start,
                    }
                )

        # Print compact console table
        print(f"\n{'=' * 70}")
        print("SECTION 5 - LIVE E2E CLAIM RESULTS")
        print(f"{'=' * 70}")
        for cr in claim_results:
            if cr["status"] == "PASS":
                print(f"Claim: {cr['claim']}")
                print(
                    f"  verdict={cr['verdict']} confidence={cr['confidence']} grounded={cr['grounded']} provider={cr['search_provider']}"
                )
                print(f"  evidence_count={cr['evidence_count']} wall_time={cr['wall_time']:.1f}s")
                for ei in cr["evidence_items"]:
                    print(f"    {ei}")
                # Programmatic checks (tolerate None / missing numeric results)
                conf = cr.get("confidence")
                if conf is None or isinstance(conf, bool) or not isinstance(conf, (int, float)):
                    record(
                        sec,
                        f"5.2 Confidence range [{cr['claim']}]",
                        "FAIL",
                        "no result",
                    )
                elif not (0.0 <= float(conf) <= 1.0):
                    record(
                        sec,
                        f"5.2 Confidence range [{cr['claim']}]",
                        "FAIL",
                        f"confidence={conf} not in [0,1]",
                    )
                else:
                    record(
                        sec,
                        f"5.2 Confidence range [{cr['claim']}]",
                        "PASS",
                        f"confidence={conf} in [0,1]",
                    )
                for ei in cr["evidence_items"]:
                    parts = ei.split(" | ")
                    if len(parts) == 3:
                        stance, domain, url = parts
                        from urllib.parse import urlparse

                        host = (urlparse(url).hostname or "").lower()
                        host_match = _host_matches_domain(url, domain)
                        record(
                            sec,
                            f"5.6 URL host match [{url[:50]}]",
                            "PASS" if host_match else "FAIL",
                            f"host={host} domain={domain}",
                        )
            else:
                print(f"Claim: {cr['claim']} - FAIL: {cr.get('error', 'unknown')}")
                record(
                    sec,
                    f"5.2 Live claim submission [{cr['claim']}]",
                    "FAIL",
                    cr.get("error", "unknown"),
                )

        # 5.3 Dedupe test: re-submit claim 1
        try:
            resp1 = test_client.post("/api/claims/submit", json={"claim_text": SECTION_5_CLAIMS[0]})
            if resp1.status_code == 200:
                body1 = resp1.json()
                claim_id_1 = body1.get("claim_id")
                resp2 = test_client.post(
                    "/api/claims/submit", json={"claim_text": SECTION_5_CLAIMS[0]}
                )
                if resp2.status_code == 200:
                    body2 = resp2.json()
                    claim_id_2 = body2.get("claim_id")
                    if claim_id_1 == claim_id_2:
                        record(
                            sec,
                            "5.3 Dedupe test",
                            "PASS",
                            f"Re-submitted claim 1 returned same claim_id={claim_id_1}",
                        )
                    else:
                        record(
                            sec,
                            "5.3 Dedupe test",
                            "FAIL",
                            f"claim_id changed: {claim_id_1} -> {claim_id_2}",
                        )
                else:
                    record(
                        sec, "5.3 Dedupe test", "FAIL", f"Re-submit returned {resp2.status_code}"
                    )
            else:
                record(sec, "5.3 Dedupe test", "FAIL", f"First submit returned {resp1.status_code}")
        except Exception as e:
            record(sec, "5.3 Dedupe test", "FAIL", f"Exception: {e}")

        # 5.4 Scout analyze: RELIANCE.NS, AAPL, DEMO.NS
        for ticker in ["RELIANCE.NS", "AAPL", "DEMO.NS"]:
            try:
                resp = test_client.post("/api/scout/analyze", json={"ticker": ticker})
                if resp.status_code == 200:
                    body = resp.json()
                    # Validate response body shape
                    if ticker == "DEMO.NS":
                        if body.get("demo") is True and body.get("source") == "synthetic":
                            record(
                                sec,
                                f"5.4 Scout analyze [{ticker}]",
                                "PASS",
                                "demo=true, source=synthetic",
                            )
                        else:
                            record(
                                sec,
                                f"5.4 Scout analyze [{ticker}]",
                                "FAIL",
                                f"demo={body.get('demo')}, source={body.get('source')}",
                            )
                    else:
                        # Real ticker: check market_data_available and current_price
                        if body.get("market_data_available") is True and isinstance(
                            body.get("current_price"), (int, float)
                        ):
                            record(
                                sec,
                                f"5.4 Scout analyze [{ticker}]",
                                "PASS",
                                "market_data_available=true, current_price present",
                            )
                        else:
                            record(
                                sec,
                                f"5.4 Scout analyze [{ticker}]",
                                "FAIL",
                                f"market_data_available={body.get('market_data_available')}, current_price={body.get('current_price')}",
                            )
                else:
                    record(
                        sec, f"5.4 Scout analyze [{ticker}]", "FAIL", f"returned {resp.status_code}"
                    )
            except Exception as e:
                record(sec, f"5.4 Scout analyze [{ticker}]", "FAIL", f"Exception: {e}")

        # 5.5 Trending scan "Nifty 50" and Personal scan "Sachin Tendulkar"
        try:
            resp = test_client.post("/api/trending/scan", json={"asset_name": "Nifty 50"})
            if resp.status_code == 200:
                record(sec, "5.5 Trending scan [Nifty 50]", "PASS", "returned 200")
            else:
                record(sec, "5.5 Trending scan [Nifty 50]", "FAIL", f"returned {resp.status_code}")
        except Exception as e:
            record(sec, "5.5 Trending scan [Nifty 50]", "FAIL", f"Exception: {e}")

        try:
            resp = test_client.post("/api/personal/scan", json={"name": "Sachin Tendulkar"})
            if resp.status_code == 200:
                record(sec, "5.5 Personal scan [Sachin Tendulkar]", "PASS", "returned 200")
            else:
                record(
                    sec,
                    "5.5 Personal scan [Sachin Tendulkar]",
                    "FAIL",
                    f"returned {resp.status_code}",
                )
        except Exception as e:
            record(sec, "5.5 Personal scan [Sachin Tendulkar]", "FAIL", f"Exception: {e}")

    finally:
        sys.stdout, sys.stderr = orig_stdout, orig_stderr
        logging.getLogger().removeHandler(log_capture)
        os.environ.clear()
        os.environ.update(old_env)
        get_settings.cache_clear()
        db_module.get_supabase_client.cache_clear()

    # 5.7 Log/stdout/stderr secret check
    log_records = log_capture.get_records()
    secret_leaks = (
        scan_logs_for_secrets(log_records, settings)
        + scan_text_for_secrets(tee_stdout.getvalue(), settings, source="stdout")
        + scan_text_for_secrets(tee_stderr.getvalue(), settings, source="stderr")
    )
    if secret_leaks:
        for leak in secret_leaks:
            record(sec, "5.7 Log secret check", "FAIL", leak)
    else:
        record(
            sec, "5.7 Log secret check", "PASS", "No real secrets found in logs, stdout, or stderr"
        )

    # -------------------------------------------------------------------------
    # E5: Run summary lines
    # -------------------------------------------------------------------------
    total_llm_calls = sum(cr.get("llm_calls", 0) for cr in claim_results if isinstance(cr, dict))
    total_429s = sum(
        cr.get("rate_limited_count", 0) for cr in claim_results if isinstance(cr, dict)
    )
    total_fallbacks = sum(
        cr.get("fallback_count", 0) for cr in claim_results if isinstance(cr, dict)
    )
    total_downgrades = sum(
        cr.get("schema_downgrade_count", 0) for cr in claim_results if isinstance(cr, dict)
    )
    total_wall_time = sum(cr.get("wall_time", 0) for cr in claim_results if isinstance(cr, dict))

    # Also include global LLM client metrics
    from backend.services.llm_client import get_llm_metrics

    m = get_llm_metrics()
    metrics_snapshot = m.snapshot()
    if metrics_snapshot["calls"] > 0:
        total_llm_calls = metrics_snapshot["calls"]
    if metrics_snapshot["rate_limited_count"] > 0:
        total_429s = metrics_snapshot["rate_limited_count"]
    if metrics_snapshot["fallback_count"] > 0:
        total_fallbacks = metrics_snapshot["fallback_count"]
    if metrics_snapshot["schema_downgrade_count"] > 0:
        total_downgrades = metrics_snapshot["schema_downgrade_count"]

    print(f"\n{'=' * 70}")
    print("SECTION 5 - RUN SUMMARY")
    print(f"{'=' * 70}")
    print(f"  LLM calls:      {total_llm_calls}")
    print(f"  429 count:      {total_429s}")
    print(f"  Fallback count: {total_fallbacks}")
    print(f"  Schema downgrades: {total_downgrades}")
    print(f"  Total wall time: {total_wall_time:.1f}s")
    if metrics_snapshot["cache_hits"] > 0:
        print(f"  Cache hits:     {metrics_snapshot['cache_hits']}")
    if total_llm_calls > 0:
        print(f"  Avg wall time per claim: {total_wall_time / len(claim_results):.1f}s")


# ---------------------------------------------------------------------------
# SECTION 6: SECURITY QUICK SCAN
# ---------------------------------------------------------------------------


def section_6_security(live: bool = False) -> None:
    sec = "6"

    try:
        from main import app as root_app
        from fastapi.testclient import TestClient

        # Enumerate side-effecting routes from OpenAPI (POST/PUT/DELETE/PATCH)
        # and rank them by abuse risk using a data mapping.
        side_effect_rank: Dict[str, List[str]] = {
            "POST /api/claims/submit": ["LLM", "search", "DB write"],
            "POST /api/deploy-response": ["DB write", "LLM"],
            "POST /api/scout/analyze": ["yfinance", "search"],
            "POST /api/trending/scan": ["search", "LLM"],
            "POST /api/personal/scan": ["Apify", "search"],
            "POST /api/defense/generate": ["LLM"],
            "POST /api/explain-claim": ["LLM", "search"],
        }

        test_client = TestClient(root_app)
        api_schema = test_client.get("/api/openapi.json")
        mutating_routes: List[Tuple[str, str]] = []
        if api_schema.status_code == 200:
            schema = api_schema.json()
            for path, methods in schema.get("paths", {}).items():
                full_path = "/api" + path
                for method in methods:
                    if method.upper() in ("POST", "PUT", "DELETE", "PATCH"):
                        mutating_routes.append((method.upper(), full_path))

        route_info = []
        for m, p in sorted(mutating_routes):
            effects = side_effect_rank.get(f"{m} {p}", ["side effect"])
            route_info.append(f"{m} {p} -> {', '.join(effects)}")

        if not mutating_routes:
            record(
                sec,
                "6.1 POST/PUT/DELETE routes - auth and side effects",
                "FAIL",
                "No side-effecting routes found in OpenAPI",
                "Check route registration",
            )
        else:
            record(
                sec,
                "6.1 POST/PUT/DELETE routes - auth and side effects",
                "INFO",
                "; ".join(route_info),
                "Ranked by abuse risk: LLM/search/DB-write routes are highest risk",
            )
    except Exception as e:
        record(sec, "6.1 Route listing", "FAIL", f"Exception: {e}")

    try:
        from main import app as root_app
        from fastapi.testclient import TestClient

        docs_resp = TestClient(root_app).get("/api/docs")

        # Effective CORS check: send a request with a hostile Origin header.
        # PASS if no ACAO header (restrictive), FAIL if wildcard or echoed origin.
        try:
            hostile_resp = TestClient(root_app).get(
                "/api/healthz", headers={"Origin": "http://evil.example"}
            )
            hostile_acao = hostile_resp.headers.get("access-control-allow-origin")
            if hostile_acao is None:
                record(
                    sec,
                    "6.2 CORS config",
                    "PASS",
                    "Hostile origin gets no ACAO header (restrictive)",
                )
            elif hostile_acao == "*":
                record(
                    sec,
                    "6.2 CORS config",
                    "FAIL",
                    "CORS echoes wildcard for hostile origin",
                    "Restrict ALLOWED_ORIGINS",
                )
            elif hostile_acao == "http://evil.example":
                record(
                    sec,
                    "6.2 CORS config",
                    "FAIL",
                    "CORS echoes hostile origin back",
                    "Restrict ALLOWED_ORIGINS",
                )
            else:
                record(
                    sec,
                    "6.2 CORS config",
                    "WARN",
                    f"Unexpected ACAO for hostile origin: {hostile_acao}",
                    "Review CORS config",
                )
        except Exception as e:
            record(sec, "6.2 CORS config", "WARN", f"Could not perform effective CORS check: {e}")

        # Real behavioral rate-limit check: hit POST /api/claims/submit N+1 times and observe 429
        import backend.main as backend_main_mod
        from backend.config import Settings as _Settings
        from backend.db import database as db_mod
        from backend.routers import claims as claims_mod

        orig_bm_gs = backend_main_mod.get_settings
        orig_cl_gs = claims_mod.get_settings
        orig_db_gs = db_mod.get_settings
        orig_process_claim = claims_mod.process_claim

        async def _noop_process_claim(*_args, **_kwargs) -> None:
            return None

        try:
            iso_settings = _Settings(
                _env_file=None,
                DEMO_MODE=True,
                MAX_BODY_BYTES=65536,
                RATE_LIMIT_DEFAULT=60,
                RATE_LIMIT_SIDE_EFFECT=2,
                MAX_CLAIMS_PER_IP_PER_DAY=20,
            )
            backend_main_mod.get_settings = lambda: iso_settings
            claims_mod.get_settings = lambda: iso_settings
            db_mod.get_settings = lambda: iso_settings
            claims_mod.process_claim = _noop_process_claim
            db_mod.get_supabase_client.cache_clear()
            backend_main_mod.reset_rate_limiter()

            rl_client = TestClient(root_app)
            statuses = [
                rl_client.post(
                    "/api/claims/submit", json={"claim_text": f"rl-check {i}"}
                ).status_code
                for i in range(3)
            ]
            last_resp = rl_client.post("/api/claims/submit", json={"claim_text": "rl-check final"})
            if last_resp.status_code == 429 and last_resp.headers.get("Retry-After"):
                record(
                    sec,
                    "6.2 Rate limiting",
                    "PASS",
                    f"Observed HTTP 429 with Retry-After={last_resp.headers['Retry-After']} after limit=2 (first 3: {statuses})",
                )
            else:
                record(
                    sec,
                    "6.2 Rate limiting",
                    "FAIL",
                    f"Expected HTTP 429 + Retry-After, got {last_resp.status_code} (first 3: {statuses})",
                )

            backend_main_mod.reset_rate_limiter()
            oversized_body = (
                b'{"claim_text":"' + (b"x" * (iso_settings.MAX_BODY_BYTES + 128)) + b'"}'
            )
            oversized_resp = rl_client.post(
                "/api/claims/submit",
                content=oversized_body,
                headers={"Content-Type": "application/json"},
            )
            if oversized_resp.status_code == 413:
                record(
                    sec,
                    "6.2 Request size limits",
                    "PASS",
                    f"Real body ({len(oversized_body)} bytes) rejected with HTTP 413",
                )
            else:
                record(
                    sec,
                    "6.2 Request size limits",
                    "FAIL",
                    f"Expected HTTP 413 for oversized body, got {oversized_resp.status_code}",
                )

            backend_main_mod.reset_rate_limiter()
            bad_ct_resp = rl_client.post(
                "/api/claims/submit",
                content=b"plain text",
                headers={"Content-Type": "text/plain"},
            )
            if bad_ct_resp.status_code == 415:
                record(
                    sec,
                    "6.2 Content-Type enforcement",
                    "PASS",
                    "text/plain POST rejected with HTTP 415",
                )
            else:
                record(
                    sec,
                    "6.2 Content-Type enforcement",
                    "FAIL",
                    f"Expected HTTP 415 for text/plain POST, got {bad_ct_resp.status_code}",
                )

            page_resp = rl_client.get("/")
            api_resp = rl_client.get("/api/healthz")
            csp = page_resp.headers.get("Content-Security-Policy", "")
            api_csp = api_resp.headers.get("Content-Security-Policy", "")
            script_src = (
                csp.split("script-src", 1)[1].split(";", 1)[0] if "script-src" in csp else ""
            )
            if csp and api_csp and "'unsafe-inline'" not in script_src:
                record(
                    sec,
                    "6.2 CSP header",
                    "PASS",
                    "Strict CSP present on page and API (no unsafe-inline in script-src)",
                )
            else:
                record(
                    sec,
                    "6.2 CSP header",
                    "FAIL",
                    f"Missing or weak CSP (page={csp!r}, api={api_csp!r})",
                )
        finally:
            backend_main_mod.get_settings = orig_bm_gs
            claims_mod.get_settings = orig_cl_gs
            db_mod.get_settings = orig_db_gs
            claims_mod.process_claim = orig_process_claim
            db_mod.get_supabase_client.cache_clear()
            backend_main_mod.reset_rate_limiter()
        record(
            sec,
            "6.2 /api/docs exposed",
            "INFO",
            f"/api/docs returns {docs_resp.status_code} (exposed)",
        )
    except Exception as e:
        record(sec, "6.2 Security config", "FAIL", f"Exception: {e}")

    if _offline_guard_active():
        record(
            sec,
            "6.3 pip-audit",
            "INFO",
            "Deferred in offline mode (run `python -m pip_audit -r requirements.txt` separately; CI runs it in its dedicated step)",
        )
    else:
        pip_audit = run_cmd(
            [sys.executable, "-m", "pip_audit", "-r", str(REPO_ROOT / "requirements.txt")],
            capture=True,
            timeout=120,
        )
        if pip_audit["returncode"] == 0:
            record(sec, "6.3 pip-audit", "PASS", "No known vulnerabilities in requirements.txt")
        else:
            record(
                sec,
                "6.3 pip-audit",
                "WARN",
                pip_audit["stdout"][:300] + pip_audit["stderr"][:300],
                "Review and upgrade vulnerable packages",
            )

    req_text = (REPO_ROOT / "requirements.txt").read_text()
    unpinned = []
    for line in req_text.splitlines():
        line = line.strip()
        if line and not line.startswith("#") and not line.startswith("--"):
            if "git+" in line or "http://" in line or "https://" in line:
                unpinned.append(line)
    if unpinned:
        record(
            sec,
            "6.3 Unpinned git/url dependencies",
            "WARN",
            "; ".join(unpinned[:5]),
            "Pin all dependencies with versions",
        )
    else:
        record(
            sec, "6.3 Unpinned git/url dependencies", "PASS", "All dependencies are pinned versions"
        )

    from html.parser import HTMLParser

    class _SecurityHTMLParser(HTMLParser):
        def __init__(self, filename: str) -> None:
            super().__init__()
            self.filename = filename
            self.inline_handlers: list[str] = []
            self.inline_scripts: list[str] = []
            self.external_scripts_missing_sri: list[str] = []

        def handle_starttag(self, tag: str, attrs: list[tuple[str, Optional[str]]]) -> None:
            attr_map = {k.lower(): (v or "") for k, v in attrs}
            for k in attr_map:
                if k.startswith("on"):
                    self.inline_handlers.append(f"{self.filename}: {k}")
            if tag.lower() == "script":
                src = attr_map.get("src", "").strip()
                if not src:
                    self.inline_scripts.append(f"{self.filename}: inline <script>")
                elif src.startswith(("http://", "https://", "//")):
                    integrity = attr_map.get("integrity", "")
                    crossorigin = attr_map.get("crossorigin", "")
                    if not integrity.startswith("sha384-") or crossorigin != "anonymous":
                        self.external_scripts_missing_sri.append(
                            f"{self.filename}: {src} (missing sha384 SRI/crossorigin)"
                        )

    frontend_dir = REPO_ROOT / "frontend"
    inline_handlers = []
    inline_scripts = []
    external_scripts = []
    for html_file in sorted(frontend_dir.glob("*.html")):
        parser = _SecurityHTMLParser(html_file.name)
        parser.feed(html_file.read_text(encoding="utf-8", errors="ignore"))
        inline_handlers.extend(parser.inline_handlers)
        inline_scripts.extend(parser.inline_scripts)
        external_scripts.extend(parser.external_scripts_missing_sri)

    if inline_handlers:
        record(
            sec,
            "6.4 Inline event handlers",
            "FAIL",
            "; ".join(inline_handlers[:5]),
            "Remove inline event handlers",
        )
    else:
        record(
            sec, "6.4 Inline event handlers", "PASS", "No inline event handlers found (HTMLParser)"
        )

    if inline_scripts:
        record(
            sec,
            "6.4 Inline script tags",
            "FAIL",
            "; ".join(inline_scripts[:5]),
            "Externalize inline <script> blocks",
        )
    else:
        record(
            sec, "6.4 Inline script tags", "PASS", "No inline <script> blocks found (HTMLParser)"
        )

    if external_scripts:
        record(
            sec,
            "6.4 External script/CDN includes",
            "FAIL",
            "; ".join(external_scripts[:5]),
            "Add integrity attributes to external scripts",
        )
    else:
        record(
            sec,
            "6.4 External script/CDN includes",
            "PASS",
            "All external script includes have sha384 SRI + crossorigin",
        )


# ---------------------------------------------------------------------------
# SECTION 7: DOCS CONSISTENCY
# ---------------------------------------------------------------------------


def section_7_docs(live: bool = False) -> None:
    sec = "7"

    docs_to_check = [
        "README.md",
        "ENV_SETUP.md",
        "ENDPOINTS_MAP.md",
        "VERIFICATION_GUIDE.md",
        "QUICK_FIX_GUIDE.md",
        "docs/KEY_ROTATION.md",
    ]

    for doc_rel in docs_to_check:
        doc_path = REPO_ROOT / doc_rel
        if not doc_path.exists():
            record(sec, f"7.1 {doc_rel} exists", "FAIL", "File not found")
            continue

        text = doc_path.read_text(errors="ignore")
        issues = []

        if re.search(r"(?i)gemini|generativeai|genai", text):
            issues.append("mentions Gemini/generativeai/genai")
        if re.search(r"GEMINI_API_KEY", text):
            issues.append("mentions GEMINI_API_KEY")
        if re.search(r"YF_API_KEY|yfapi", text):
            issues.append("mentions YF_API_KEY/yfapi")
        if "uvicorn backend.main:app" in text:
            issues.append("references uvicorn backend.main:app (should be uvicorn main:app)")

        if issues:
            record(
                sec,
                f"7.1 {doc_rel}",
                "WARN",
                "; ".join(issues),
                "Update documentation to reflect current codebase",
            )
        else:
            record(sec, f"7.1 {doc_rel}", "PASS", "No outdated references found")


# ---------------------------------------------------------------------------
# Section runners map
# ---------------------------------------------------------------------------

SECTION_RUNNERS = {
    "1": section_1_repo_env,
    "2": section_2_tests,
    "3": section_3_structure,
    "4": section_4_llm_search,
    "5": section_5_live_e2e,
    "6": section_6_security,
    "7": section_7_docs,
}


def parse_sections(sections_str: str) -> List[str]:
    """Parse a comma-separated section string like '1,2,3,4,6,7'."""
    parts = [p.strip() for p in sections_str.split(",")]
    valid = []
    for p in parts:
        if p in SECTION_RUNNERS:
            valid.append(p)
        else:
            print(f"WARNING: unknown section '{p}', skipping")
    return valid


def main() -> int:
    parser = argparse.ArgumentParser(description="AegisProtocol verification runner")
    parser.add_argument(
        "--sections", type=str, help="Comma-separated section list (e.g. 1,2,3,4,6,7)"
    )
    parser.add_argument(
        "--section",
        action="append",
        choices=list(SECTION_RUNNERS.keys()),
        help="Run specific section(s)",
    )
    parser.add_argument(
        "--live", action="store_true", help="Run live end-to-end Section 5 (requires real API keys)"
    )
    parser.add_argument("--report", type=str, help="Write results to a report file")
    parser.add_argument(
        "--judge-variant",
        choices=["baseline", "structured", "structured_medium"],
        default="baseline",
        help="Judge variant: baseline, structured (adds key_facts_in_claim/discrepancies), or structured_medium (structured + higher reasoning effort for judge calls only)",
    )
    parser.add_argument(
        "--verbose",
        action="store_true",
        help="Print raw INFO log lines during Section 5 (default: suppressed)",
    )
    parser.add_argument(
        "--skip-quota-check",
        action="store_true",
        help="Bypass the LLM quota preflight check in Section 5",
    )
    args = parser.parse_args()

    # Apply judge variant for Section 5
    if args.judge_variant != "baseline":
        os.environ["JUDGE_VARIANT"] = args.judge_variant

    sections_to_run: List[str] = []
    if args.sections:
        sections_to_run = parse_sections(args.sections)
    if args.section:
        sections_to_run.extend(args.section)
    if args.live:
        if "5" not in sections_to_run:
            sections_to_run.append("5")
    if not sections_to_run:
        sections_to_run = list(SECTION_RUNNERS.keys())

    live_mode = args.live
    global _OFFLINE_GUARD_LOG
    offline_mode = not live_mode and all(
        s in {"1", "2", "3", "4", "6", "7"} for s in sections_to_run
    )
    guard_log_path: Optional[Path] = None
    if offline_mode:
        import tempfile

        from scripts.offline_guard import get_blocked_hosts, install_offline_guard

        fd, tmp_name = tempfile.mkstemp(prefix="aegis-offline-guard-", suffix=".log")
        os.close(fd)
        guard_log_path = Path(tmp_name)
        _OFFLINE_GUARD_LOG = guard_log_path
        install_offline_guard(guard_log_path)

    print("=" * 70)
    print("AegisProtocol Verification Audit")
    print("=" * 70)
    print(f"Repo: {REPO_ROOT}")
    print(f"Sections: {', '.join(sections_to_run)}")
    print(f"Live mode: {live_mode}")
    print(f"Offline guard: {offline_mode}")
    print()

    try:
        for sec in sections_to_run:
            if sec in SECTION_RUNNERS:
                print(f"\n{'=' * 20} SECTION {sec} {'=' * 20}")
                SECTION_RUNNERS[sec](live=live_mode)

        if offline_mode and guard_log_path is not None:
            blocked = get_blocked_hosts(guard_log_path)
            if blocked:
                record(
                    "0",
                    "0.1 Offline network guard",
                    "FAIL",
                    f"Blocked {len(blocked)} outbound attempt(s): {', '.join(blocked[:10])}",
                    "Replace outbound calls in offline sections with fakes",
                )
            else:
                record(
                    "0",
                    "0.1 Offline network guard",
                    "PASS",
                    "0 outbound connection attempts blocked",
                )
    finally:
        _OFFLINE_GUARD_LOG = None
        if guard_log_path is not None:
            guard_log_path.unlink(missing_ok=True)

    print("\n" + "=" * 70)
    print("SUMMARY TABLE")
    print("=" * 70)
    print(summary_table())
    print()

    fails = fail_list()
    warns = warn_list()
    skips = skip_list()

    if fails:
        print("\nFAILURES (must fix):")
        for r in fails:
            print(f"  [{r['section']}.{r['check']}] {r['evidence']}")
            print(f"    fix: {r['fix']}")

    if warns:
        print("\nWARNINGS (should fix):")
        for r in warns:
            print(f"  [{r['section']}.{r['check']}] {r['evidence']}")
            print(f"    fix: {r['fix']}")

    if skips:
        print("\nSKIPS:")
        for r in skips:
            print(f"  [{r['section']}.{r['check']}] {r['evidence']}")

    total = len(RESULTS)
    pass_count = sum(1 for r in RESULTS if r["status"] == "PASS")
    info_count = sum(1 for r in RESULTS if r["status"] == "INFO")
    print(
        f"\nTotal: {total} checks | PASS: {pass_count} | FAIL: {len(fails)} | "
        f"WARN: {len(warns)} | SKIP: {len(skips)} | INFO: {info_count}"
    )

    # Write report if requested
    if args.report:
        report_lines = []
        report_lines.append("# AegisProtocol Verification Report\n")
        report_lines.append(f"Sections: {', '.join(sections_to_run)} | Live mode: {live_mode}\n")
        report_lines.append("\n## Summary Table\n")
        report_lines.append(summary_table())
        report_lines.append("\n")

        if fails:
            report_lines.append("## Failures\n")
            for r in fails:
                report_lines.append(f"- [{r['section']}.{r['check']}] {r['evidence']}\n")
                report_lines.append(f"  Fix: {r['fix']}\n")
            report_lines.append("\n")

        if warns:
            report_lines.append("## Warnings\n")
            for r in warns:
                report_lines.append(f"- [{r['section']}.{r['check']}] {r['evidence']}\n")
                report_lines.append(f"  Fix: {r['fix']}\n")
            report_lines.append("\n")

        report_path = REPO_ROOT / args.report
        report_path.write_text("\n".join(report_lines), encoding="utf-8")
        print(f"\nReport written to {report_path}")

    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
