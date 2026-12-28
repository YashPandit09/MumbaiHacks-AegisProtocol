#!/usr/bin/env python3
"""State report script.

Prints raw, reproducible evidence about the current state of the AegisProtocol
repo on branch prod-hardening. Designed to be run locally by the developer
and its output pasted into conversation.

Covers:
  a) Git status/log/branch/remote info
  b) Effective non-secret settings + which .env.example keys are missing
  c) Strict JSON schema for JudgeVerdictSchema + schema walk results
  d) llm_capabilities.json contents + effective json mode for configured model
  e) Source tier table for named domains
  f) Deterministic demo of evidence/confidence logic with three fake source sets
  g) pytest summary + durations of 10 slowest tests, ruff, pip check, pip-audit
  h) eval/claims.jsonl first 12 lines or eval_claims.py --help, or NOT PRESENT

Everything is computed at runtime; no hard-coded values.
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Any, Optional

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))


def run(cmd: list[str]) -> tuple[int, str, str]:
    """Run a command and return (returncode, stdout, stderr)."""
    import subprocess as _sp

    try:
        proc = _sp.run(
            cmd, capture_output=True, text=True, timeout=120, errors="replace", cwd=REPO_ROOT
        )
        return proc.returncode, proc.stdout or "", proc.stderr or ""
    except _sp.TimeoutExpired as e:
        return (
            -1,
            e.stdout.decode(errors="replace") if isinstance(e.stdout, bytes) else (e.stdout or ""),
            e.stderr.decode(errors="replace") if isinstance(e.stderr, bytes) else (e.stderr or ""),
        )
    except Exception as e:
        return -1, "", str(e)


def section(title: str) -> None:
    print(f"\n{'=' * 70}")
    print(title)
    print(f"{'=' * 70}")


def git_info() -> None:
    """a) Git branch, log, rev-list count, status."""
    section("A) GIT STATUS / LOG / BRANCH / REMOTE")
    rc, out, err = run(["git", "rev-parse", "--abbrev-ref", "HEAD"])
    print(f"Branch: {out.strip() if rc == 0 else 'UNKNOWN'}")
    rc, out, err = run(["git", "log", "--oneline", "-n", "15"])
    print("Last 15 commits:")
    print(out if rc == 0 else f"(git log failed: {err})")
    rc, out, err = run(["git", "rev-list", "--count", "origin/main..HEAD"])
    print(f"Commits ahead of origin/main: {out.strip() if rc == 0 else 'UNKNOWN'}")
    rc, out, err = run(["git", "status", "--short"])
    print(f"Working tree status:\n{out if rc == 0 else f'(git status failed: {err})'}")


def effective_settings() -> None:
    """b) Effective non-secret settings + missing .env.example keys."""
    section("B) EFFECTIVE SETTINGS (no secret values)")
    os.environ.setdefault("ENVIRONMENT", "development")
    os.environ.setdefault("DEMO_MODE", "false")
    os.environ.setdefault("LLM_JSON_MODE", "json_schema")
    os.environ.setdefault("SEARCH_PROVIDER", "tavily")

    from backend.config import Settings

    s = Settings()
    summary = s.safe_summary()
    for key in sorted(summary):
        print(f"  {key}: {summary[key]}")

    # Derive env var presence from the exact same Settings instance so it never contradicts safe_summary().
    print("\nEnv var presence (from settings):")
    for key in [
        "LLM_API_KEY",
        "TAVILY_API_KEY",
        "APIFY_TOKEN",
        "ADMIN_API_KEY",
        "SUPABASE_URL",
        "SUPABASE_SERVICE_ROLE_KEY",
        "TWILIO_ACCOUNT_SID",
        "TWILIO_AUTH_TOKEN",
        "TWILIO_PHONE_NUMBER",
    ]:
        raw_val = getattr(s, key, None)
        if hasattr(raw_val, "get_secret_value"):
            val = raw_val.get_secret_value()
        else:
            val = raw_val
        if val is None or str(val).strip() == "":
            print(f"  {key}: NOT SET")
        else:
            print(
                f"  {key}: {'placeholder' if _is_placeholder(str(val)) else 'SET (value hidden)'}"
            )


def _is_placeholder(value: Optional[str]) -> bool:
    if not value:
        return True
    v = value.strip().strip('"').strip("'").lower()
    if not v:
        return True
    markers = ("your-", "changeme", "your-project", "replace-me", "xxx", "example.com")
    return any(m in v for m in markers) or len(v) < 8


def strict_schema_walk() -> None:
    """c) Strict JSON schema for JudgeVerdictSchema + schema walk results."""
    section("C) STRICT JSON SCHEMA FOR JudgeVerdictSchema + SCHEMA WALK")
    from backend.services.claim_pipeline import JudgeVerdictSchema
    from backend.services import llm_client

    fmt = llm_client._build_json_schema_format(JudgeVerdictSchema)
    print("Raw strict schema (pretty-printed):")
    print(json.dumps(fmt, indent=2))

    schema_dict = fmt["json_schema"]["schema"]

    def check_obj(node: Any, path: str = "root") -> list[str]:
        """Walk the schema; return list of problem descriptions."""
        problems: list[str] = []
        if isinstance(node, dict):
            props = node.get("properties", {})
            required = set(node.get("required", []))

            # Check additionalProperties
            if node.get("type") == "object" or "properties" in node:
                if node.get("additionalProperties") is not False:
                    problems.append(
                        f"{path}: additionalProperties is not False (value={node.get('additionalProperties')})"
                    )
                # Check required covers all properties
                missing_required = set(props.keys()) - set(required)
                if missing_required:
                    problems.append(f"{path}: required missing keys: {sorted(missing_required)}")
                # Check for unsupported keywords
                unsupported = [
                    "minimum",
                    "maximum",
                    "minLength",
                    "maxLength",
                    "minItems",
                    "maxItems",
                    "default",
                    "format",
                    "pattern",
                    "examples",
                    "title",
                ]
                found_unsupported = [k for k in unsupported if k in node]
                if found_unsupported:
                    problems.append(f"{path}: unsupported keywords: {found_unsupported}")

            # Recurse into properties
            for pname, pnode in props.items():
                if isinstance(pnode, dict):
                    problems.extend(check_obj(pnode, f"{path}.{pname}"))
            # Recurse into $defs
            for dname, dnode in node.get("$defs", {}).items():
                if isinstance(dnode, dict):
                    problems.extend(check_obj(dnode, f"{path}.$defs.{dname}"))
            # Recurse into items
            if "items" in node:
                problems.extend(check_obj(node["items"], f"{path}.items"))
            # Recurse into anyOf/oneOf/allOf
            for kw in ("anyOf", "oneOf", "allOf"):
                if kw in node:
                    for idx, item in enumerate(node[kw]):
                        if isinstance(item, dict):
                            problems.extend(check_obj(item, f"{path}.{kw}[{idx}]"))
        return problems

    problems = check_obj(schema_dict)
    print("\nSchema walk results:")
    print(f"  Total problems found: {len(problems)}")
    for p in problems:
        print(f"  - {p}")
    if not problems:
        print(
            "  All object nodes have additionalProperties=false and required == list(properties)."
        )


def llm_capabilities() -> None:
    """d) llm_capabilities.json contents + effective json mode."""
    section("D) LLM CAPABILITIES + EFFECTIVE JSON MODE")
    cap_path = REPO_ROOT / "backend" / "data" / "llm_capabilities.json"
    if cap_path.exists():
        caps = json.loads(cap_path.read_text(encoding="utf-8"))
        print("llm_capabilities.json contents:")
        print(json.dumps(caps, indent=2))
    else:
        caps = {}
        print("llm_capabilities.json: NOT FOUND")

    from backend.config import Settings
    from backend.services import llm_client

    s = Settings()
    model = s.LLM_MODEL
    mode = llm_client.get_effective_json_mode(model)
    print(f"\nEffective JSON mode for model={model}: {mode}")
    print(f"  LLM_JSON_MODE setting: {s.LLM_JSON_MODE}")


def source_tier_table() -> None:
    """e) Source tier table for named domains."""
    section("E) SOURCE TIER TABLE")
    from backend.services.source_quality import classify_tier, is_denylisted

    domains = [
        "who.int",
        "politifact.com",
        "leadstories.com",
        "usatoday.com",
        "cbsnews.com",
        "cnbctv18.com",
        "economictimes.indiatimes.com",
        "m.economictimes.com",
        "economictimes.com",
        "pib.gov.in",
        "realclearscience.com",
        "consensus.app",
        "astronimus.com",
        "facebook.com",
        "example.org",
        "nic.in",
        "foo.gov.in",
    ]
    print(f"{'Domain':<42} {'Tier':<6} {'Denylisted':<12}")
    print("-" * 60)
    for d in domains:
        print(f"{d:<42} {classify_tier(d):<6} {is_denylisted(d)!s:<12}")


def demo_confidence() -> None:
    """f) Deterministic demo of evidence/confidence logic."""
    section("F) DEMO: CONFIDENCE LOGIC WITH FAKE SOURCES")
    from backend.services.claim_pipeline import _apply_confidence_caps, _count_agreeing_domains
    from backend.services.source_quality import classify_tier, distinct_domains_with_tiers

    scenarios = [
        {
            "name": "Earth (claim: Earth orbits Sun)",
            "claim_verdict": "True",
            "evidence": [
                {
                    "domain": "cbsnews.com",
                    "stance": "supporting",
                    "tier": classify_tier("cbsnews.com"),
                },
                {
                    "domain": "thehindu.com",
                    "stance": "supporting",
                    "tier": classify_tier("thehindu.com"),
                },
            ],
        },
        {
            "name": "Bleach (claim: Drinking bleach cures COVID-19)",
            "claim_verdict": "False",
            "evidence": [
                {"domain": "who.int", "stance": "refuting", "tier": classify_tier("who.int")},
                {
                    "domain": "politifact.com",
                    "stance": "refuting",
                    "tier": classify_tier("politifact.com"),
                },
                {
                    "domain": "cbsnews.com",
                    "stance": "refuting",
                    "tier": classify_tier("cbsnews.com"),
                },
                {
                    "domain": "example.org",
                    "stance": "neutral",
                    "tier": classify_tier("example.org"),
                },
            ],
        },
        {
            "name": "RBI (claim: RBI announced 50% interest rate)",
            "claim_verdict": "Misleading",
            "evidence": [
                {
                    "domain": "cnbctv18.com",
                    "stance": "refuting",
                    "tier": classify_tier("cnbctv18.com"),
                },
                {
                    "domain": "livemint.com",
                    "stance": "refuting",
                    "tier": classify_tier("livemint.com"),
                },
            ],
        },
    ]

    for scenario in scenarios:
        evidence = scenario["evidence"]
        verdict = scenario["claim_verdict"]
        retrieved_count = len(evidence)
        domain_tiers = distinct_domains_with_tiers(evidence)
        distinct_count = len(domain_tiers)
        has_tier12 = any(t in (1, 2) for t in domain_tiers.values())
        agreeing = _count_agreeing_domains(domain_tiers, evidence, verdict)

        reasons: list[str] = []
        if retrieved_count < 2:
            reasons.append("retrieved_count < 2 -> cap 0.50")
        if (distinct_count >= 1 and not has_tier12) or distinct_count == 1:
            reasons.append("single domain or tier-3 only -> cap 0.75")
        if agreeing == 0:
            reasons.append("0 agreeing tier-1/2 domains -> cap 0.60")
        elif agreeing < 2:
            reasons.append("only 1 agreeing tier-1/2 domain -> cap 0.85")
        if not reasons:
            reasons.append(">=2 distinct agreeing tier-1/2 domains -> max cap 0.97")

        cap = _apply_confidence_caps(0.99, retrieved_count, verdict, evidence, False)
        print(f"\n{scenario['name']}:")
        print(f"  Verdict: {verdict}")
        print(f"  Raw confidence: 0.99 -> Final: {cap}")
        for ev in evidence:
            print(f"  Evidence: domain={ev['domain']}, stance={ev['stance']}, tier={ev['tier']}")
        print(
            f"  Cap trace: retrieved={retrieved_count}, distinct_domains={domain_tiers}, "
            f"has_tier12={has_tier12}, agreeing_tier12={agreeing} -> {'; '.join(reasons)}"
        )


def pytest_and_lint() -> None:
    """g) pytest summary + durations, ruff, pip check, pip-audit."""
    section("G) PYTEST SUMMARY")
    if os.environ.get("STATE_REPORT_NESTED") == "1":
        print("pytest / ruff / pip-audit: skipped (nested test run)")
        return
    rc, out, err = run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider"])
    print(f"pytest -q: exit code {rc}")
    # Extract summary line
    for line in out.splitlines():
        if "passed" in line or "failed" in line:
            print(f"  {line}")
    if err:
        print(f"  stderr: {err[:200]}")

    # Durations of 10 slowest tests
    rc, out, err = run(
        [sys.executable, "-m", "pytest", "--durations=10", "-q", "-p", "no:cacheprovider"]
    )
    print("\nSlowest 10 tests:")
    in_durations = False
    for line in out.splitlines():
        if "slowest" in line.lower():
            in_durations = True
            print(f"  {line}")
            continue
        if in_durations:
            if line.strip() == "" or line.startswith("="):
                break
            print(f"  {line}")

    # ruff
    rc, out, err = run(
        [sys.executable, "-m", "ruff", "check", "backend", "scripts", "tests", "main.py"]
    )
    print(f"\nruff check: exit code {rc}")
    if out.strip():
        print(f"  {out.strip()[:200]}")
    if err.strip():
        print(f"  stderr: {err.strip()[:200]}")

    # pip check
    rc, out, err = run([sys.executable, "-m", "pip", "check"])
    print(f"\npip check: exit code {rc}")
    if out.strip():
        print(f"  {out.strip()}")
    if err.strip():
        print(f"  stderr: {err.strip()[:200]}")

    # pip-audit (both lock files)
    for req_file in ("requirements.txt", "requirements-dev.txt"):
        rc, out, err = run([sys.executable, "-m", "pip_audit", "-r", str(REPO_ROOT / req_file)])
        print(f"\npip-audit ({req_file}): exit code {rc}")
        if out.strip():
            print(f"  {out.strip()[:200]}")
        if err.strip():
            print(f"  stderr: {err.strip()[:200]}")


def eval_check() -> None:
    """h) eval/claims.jsonl first 12 lines or eval_claims.py --help."""
    section("H) EVAL CHECK")
    eval_claims = REPO_ROOT / "eval" / "claims.jsonl"
    if eval_claims.exists():
        print(f"eval/claims.jsonl exists ({eval_claims.stat().st_size} bytes)")
        with open(eval_claims, "r", encoding="utf-8") as f:
            for i, line in enumerate(f):
                if i >= 12:
                    break
                print(line.rstrip())
    else:
        print("eval/claims.jsonl: NOT PRESENT")

    eval_script = REPO_ROOT / "scripts" / "eval_claims.py"
    if eval_script.exists():
        print(f"\neval/claims.py exists: {eval_script}")
        rc, out, err = run([sys.executable, "scripts/eval_claims.py", "--help"])
        print(f"--help output:\n{out[:2000] if out else '(no output)'}")
        if err.strip():
            print(f"stderr: {err.strip()[:200]}")
    else:
        print("\nscripts/eval_claims.py: NOT PRESENT")


def state_report_test() -> None:
    """Hermetic test that state_report.py runs and prints all section headers."""
    import subprocess
    import sys

    result = subprocess.run(
        [sys.executable, "scripts/state_report.py"],
        capture_output=True,
        text=True,
        timeout=60,
        cwd=REPO_ROOT,
    )
    output = result.stdout
    required_sections = [
        "A) GIT STATUS / LOG / BRANCH / REMOTE",
        "B) EFFECTIVE SETTINGS",
        "C) STRICT JSON SCHEMA FOR JudgeVerdictSchema + SCHEMA WALK",
        "D) LLM CAPABILITIES + EFFECTIVE JSON MODE",
        "E) SOURCE TIER TABLE",
        "F) DEMO: CONFIDENCE LOGIC WITH FAKE SOURCES",
        "G) PYTEST SUMMARY",
        "H) EVAL CHECK",
    ]
    missing = [s for s in required_sections if s not in output]
    assert not missing, f"state_report.py missing sections: {missing}"
    print("test_state_report_runs: PASS")


def main() -> int:
    git_info()
    effective_settings()
    strict_schema_walk()
    llm_capabilities()
    source_tier_table()
    demo_confidence()
    pytest_and_lint()
    eval_check()
    print("\n" + "=" * 70)
    print("STATE REPORT COMPLETE")
    print("=" * 70)
    return 0


if __name__ == "__main__":
    sys.exit(main())
