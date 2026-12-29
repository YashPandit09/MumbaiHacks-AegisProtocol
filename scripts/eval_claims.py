#!/usr/bin/env python3
"""AegisProtocol evaluation harness (Part G).

Runs the live claim pipeline over eval/claims.jsonl, validating verdicts
against acceptable results and reporting per-tier accuracy.

Requires live mode: DEMO_MODE=false and a configured LLM_API_KEY. Exits with
code 2 otherwise.

Usage:
    python scripts/eval_claims.py [--limit N] [--pause-seconds FLOAT]
        [--judge-variant baseline|structured]
        [--tier-report]
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from backend.config import get_settings


def _require_live_keys() -> None:
    """Refuse to run unless real LLM keys are configured and DEMO_MODE is false."""
    settings = get_settings()
    if settings.DEMO_MODE:
        print("ERROR: Section 5 eval requires live mode (DEMO_MODE=false).", file=sys.stderr)
        sys.exit(2)
    if not settings.has_llm:
        print("ERROR: LLM_API_KEY not configured (placeholder or missing).", file=sys.stderr)
        sys.exit(2)


def _load_claims(limit: int | None = None) -> list[dict]:
    """Load eval claims from eval/claims.jsonl.

    Expected schema: {id, claim, expected, acceptable, category}
    """
    path = REPO_ROOT / "eval" / "claims.jsonl"
    if not path.exists():
        print(f"ERROR: {path} not found", file=sys.stderr)
        sys.exit(2)
    claims = []
    with path.open("r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            claims.append(json.loads(line))
    if limit is not None:
        claims = claims[:limit]
    return claims


async def _eval_one_claim(claim: dict, variant: str) -> dict:
    """Run a single claim through the pipeline and return result + expected."""
    from backend.services import claim_pipeline
    from backend.services.llm_client import LLMNotConfigured, LLMRateLimited

    claim_text = claim["claim"]
    expected = claim.get("expected")
    acceptable = claim.get("acceptable", [expected])
    category = claim.get("category", "unknown")
    claim_id = claim.get("id")

    try:
        result = await claim_pipeline.verify_claim_grounded(claim_text)
    except LLMRateLimited as e:
        return {
            "id": claim_id,
            "claim": claim_text,
            "expected": expected,
            "acceptable": acceptable,
            "category": category,
            "status": "QUOTA",
            "error": f"LLM rate limited: {e}",
        }
    except LLMNotConfigured as e:
        return {
            "id": claim_id,
            "claim": claim_text,
            "expected": expected,
            "acceptable": acceptable,
            "category": category,
            "status": "ERROR",
            "error": f"LLM not configured: {e}",
        }

    verdict = result.get("verdict")
    exact_match = verdict == expected
    acceptable_match = verdict in acceptable
    status = "PASS" if acceptable_match else "FAIL"

    return {
        "id": claim_id,
        "claim": claim_text,
        "expected": expected,
        "acceptable": acceptable,
        "category": category,
        "verdict": verdict,
        "exact_match": exact_match,
        "acceptable_match": acceptable_match,
        "confidence": result.get("confidence"),
        "raw_confidence": result.get("raw_confidence"),
        "grounded": result.get("grounded"),
        "search_provider": result.get("search_provider"),
        "evidence_count": len(result.get("evidence", [])),
        "evidence": result.get("evidence", []),
        "status": status,
    }


def compute_eval_metrics(results: list[dict]) -> dict[str, int | float]:
    """Compute verdict-only accuracy metrics (exact and acceptable-set)."""
    evaluated = [r for r in results if r.get("status") != "ERROR"]
    errors = len(results) - len(evaluated)
    total = len(evaluated)
    exact_matches = sum(1 for r in evaluated if r.get("verdict") == r.get("expected"))
    acceptable_matches = sum(
        1 for r in evaluated if r.get("verdict") in r.get("acceptable", [r.get("expected")])
    )
    return {
        "total": len(results),
        "evaluated": total,
        "errors": errors,
        "exact_matches": exact_matches,
        "exact_accuracy_pct": (100.0 * exact_matches / total) if total > 0 else 0.0,
        "acceptable_matches": acceptable_matches,
        "acceptable_accuracy_pct": (100.0 * acceptable_matches / total) if total > 0 else 0.0,
        "failed": total - acceptable_matches,
    }


def _format_source_quality_report(results: list[dict]) -> list[str]:
    """Report evidence-tier composition separately from verdict accuracy."""
    tier_stats: dict[str, dict[str, int]] = {}
    for r in results:
        if r.get("status") == "ERROR":
            continue
        ev = r.get("evidence", [])
        tiers = sorted({e.get("tier", 3) for e in ev})
        tier_key = ",".join(str(t) for t in tiers) if tiers else "none"
        if tier_key not in tier_stats:
            tier_stats[tier_key] = {"count": 0, "grounded": 0, "evidence_total": 0}
        tier_stats[tier_key]["count"] += 1
        tier_stats[tier_key]["evidence_total"] += len(ev)
        if r.get("grounded"):
            tier_stats[tier_key]["grounded"] += 1

    lines = []
    for tier_key in sorted(tier_stats.keys()):
        stats = tier_stats[tier_key]
        avg_ev = stats["evidence_total"] / stats["count"] if stats["count"] > 0 else 0.0
        lines.append(
            f"  tiers=[{tier_key}]: {stats['count']} claims, "
            f"grounded={stats['grounded']}/{stats['count']}, avg_evidence={avg_ev:.1f}"
        )
    return lines


def _format_tier_report(results: list[dict]) -> list[str]:
    """Backward-compatible wrapper for separate source quality report."""
    return _format_source_quality_report(results)


def _load_resume_results(path: Path) -> list[dict]:
    """Load previously completed claim results (PASS/FAIL) from a JSON checkpoint."""
    if not path.exists():
        return []
    data = json.loads(path.read_text(encoding="utf-8"))
    if isinstance(data, dict):
        items = data.get("results", [])
    elif isinstance(data, list):
        items = data
    else:
        return []
    return [r for r in items if isinstance(r, dict) and r.get("status") in ("PASS", "FAIL")]


def _save_resume_results(path: Path, results: list[dict], total_claims: int) -> None:
    """Persist checkpoint JSON so interrupted eval runs can resume safely."""
    path.parent.mkdir(parents=True, exist_ok=True)
    completed = [r for r in results if r.get("status") in ("PASS", "FAIL")]
    payload = {
        "total_claims": total_claims,
        "evaluated": len(completed),
        "incomplete": len(completed) < total_claims,
        "results": completed,
    }
    path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")


def _format_incomplete_banner(evaluated: int, total_claims: int) -> str | None:
    if evaluated < total_claims:
        return f"INCOMPLETE: {evaluated} of {total_claims} evaluated"
    return None


async def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="AegisProtocol claim evaluation harness")
    parser.add_argument("--limit", type=int, default=None, help="Max number of claims to evaluate")
    parser.add_argument(
        "--pause-seconds", type=float, default=0.0, help="Seconds to pause between claims"
    )
    parser.add_argument(
        "--judge-variant",
        choices=["baseline", "structured"],
        default="baseline",
        help="Judge variant to use",
    )
    parser.add_argument(
        "--tier-report", action="store_true", help="Print the separate source-quality report"
    )
    parser.add_argument(
        "--resume",
        type=str,
        default=None,
        help="Path to results JSON file to resume from and save progress into",
    )
    parser.add_argument(
        "--skip-quota-check",
        action="store_true",
        help="Bypass the LLM quota preflight check",
    )
    args = parser.parse_args(argv)

    os.environ["JUDGE_VARIANT"] = args.judge_variant
    get_settings.cache_clear()

    _require_live_keys()

    claims = _load_claims(args.limit)
    if not claims:
        print("No claims found in eval/claims.jsonl", file=sys.stderr)
        return 2

    resume_path = Path(args.resume) if args.resume else None
    results: list[dict] = _load_resume_results(resume_path) if resume_path else []
    done_ids = {r.get("id") for r in results}
    pending_claims = [c for c in claims if c.get("id") not in done_ids]
    needed_calls = len(pending_claims) * 2
    needed_tokens = needed_calls * 2500
    print(
        f"Estimated LLM budget needed: ~{needed_calls} calls / ~{needed_tokens} tokens "
        f"({len(pending_claims)} pending claims)"
    )

    if pending_claims and not args.skip_quota_check:
        from backend.services.llm_client import preflight_quota

        q_ok, _rem, q_msg = await preflight_quota(needed_calls, needed_tokens=needed_tokens)
        if not q_ok:
            print(f"ABORTED: {q_msg}")
            if resume_path and results:
                _save_resume_results(resume_path, results, len(claims))
            banner = _format_incomplete_banner(len(results), len(claims))
            if banner:
                print(banner)
            return 2

    print(
        f"Eval: {len(claims)} claims ({len(results)} resumed, {len(pending_claims)} pending), "
        f"judge_variant={args.judge_variant}"
    )
    print(f"{'=' * 70}")

    stopped_on_quota = False
    for idx, claim in enumerate(pending_claims, len(results) + 1):
        print(f"[{idx}/{len(claims)}] {claim['claim'][:60]}...", end=" ")
        result = await _eval_one_claim(claim, args.judge_variant)
        if result.get("status") == "QUOTA":
            stopped_on_quota = True
            print(f"\nSTOPPED: provider quota exhausted ({result.get('error', '')})")
            break
        results.append(result)
        if resume_path:
            _save_resume_results(resume_path, results, len(claims))
        print(f"  -> {result.get('verdict', 'ERROR')} (expected: {result.get('expected')})", end="")
        if result.get("status") == "FAIL":
            print(f"  MISMATCH: expected {result.get('expected')}, got {result.get('verdict')}")
        elif args.judge_variant != "baseline":
            print(
                f"  (raw_confidence={result.get('raw_confidence')}, confidence={result.get('confidence')})"
            )
        else:
            print()
        if args.pause_seconds > 0:
            await asyncio.sleep(args.pause_seconds)

    # Summary (verdict-only accuracy)
    metrics = compute_eval_metrics(results)
    failed = int(metrics["failed"]) + int(metrics["errors"])
    banner = _format_incomplete_banner(int(metrics["evaluated"]), len(claims))

    print(f"\n{'=' * 70}")
    if banner:
        print(banner)
    print(
        f"VERDICT SUMMARY: exact={metrics['exact_matches']}/{metrics['evaluated']} "
        f"({metrics['exact_accuracy_pct']:.1f}%) | "
        f"acceptable={metrics['acceptable_matches']}/{metrics['evaluated']} "
        f"({metrics['acceptable_accuracy_pct']:.1f}%) | "
        f"errors={metrics['errors']}"
    )
    if failed > 0:
        print("FAILURES:")
        for r in results:
            if r["status"] == "FAIL":
                print(
                    f"  - id={r.get('id')} {r['claim'][:60]}... "
                    f"expected={r['expected']}, got={r['verdict']}"
                )
            elif r["status"] == "ERROR":
                print(
                    f"  - id={r.get('id')} {r['claim'][:60]}... ERROR: {r.get('error', 'unknown')}"
                )

    if args.tier_report:
        print(f"\n{'=' * 70}")
        print("SOURCE QUALITY REPORT (separate from verdict accuracy)")
        print(f"{'=' * 70}")
        for line in _format_source_quality_report(results):
            print(line)

    if stopped_on_quota or banner:
        return 1
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
