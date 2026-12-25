#!/usr/bin/env python3
"""AegisProtocol evaluation harness (Part G).

Runs the live claim pipeline over eval/claims.jsonl, validating verdicts
against acceptable results and reporting per-tier accuracy.

Requires live mode: DEMO_MODE=false and a configured LLM_API_KEY. Exits with
code 2 otherwise.

Usage:
    python scripts/eval_claims.py [--limit N] [--pause-seconds FLOAT]
        [--judge-variant baseline|structured|structured_medium]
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
    from backend.services.llm_client import LLMNotConfigured

    claim_text = claim["claim"]
    expected = claim.get("expected")
    acceptable = claim.get("acceptable", [expected])
    category = claim.get("category", "unknown")
    claim_id = claim.get("id")

    try:
        result = await claim_pipeline.verify_claim_grounded(claim_text)
    except LLMNotConfigured as e:
        return {
            "id": claim_id,
            "claim": claim_text,
            "expected": expected,
            "category": category,
            "status": "ERROR",
            "error": f"LLM not configured: {e}",
        }

    verdict = result.get("verdict")
    status = "PASS" if verdict in acceptable else "FAIL"

    return {
        "id": claim_id,
        "claim": claim_text,
        "expected": expected,
        "acceptable": acceptable,
        "category": category,
        "verdict": verdict,
        "confidence": result.get("confidence"),
        "raw_confidence": result.get("raw_confidence"),
        "grounded": result.get("grounded"),
        "search_provider": result.get("search_provider"),
        "evidence_count": len(result.get("evidence", [])),
        "evidence": result.get("evidence", []),
        "status": status,
    }


def _format_tier_report(results: list[dict]) -> list[str]:
    """Compute per-tier accuracy lines across all evaluated claims (including failures)."""
    tier_stats: dict[str, dict[str, int]] = {}
    for r in results:
        if r.get("status") == "ERROR":
            continue
        ev = r.get("evidence", [])
        tiers = sorted({e.get("tier", 3) for e in ev})
        tier_key = ",".join(str(t) for t in tiers) if tiers else "none"
        if tier_key not in tier_stats:
            tier_stats[tier_key] = {"passed": 0, "total": 0}
        tier_stats[tier_key]["total"] += 1
        if r.get("status") == "PASS":
            tier_stats[tier_key]["passed"] += 1

    lines = []
    for tier_key in sorted(tier_stats.keys()):
        stats = tier_stats[tier_key]
        pct = 100.0 * stats["passed"] / stats["total"] if stats["total"] > 0 else 0.0
        lines.append(f"  tiers=[{tier_key}]: {stats['passed']}/{stats['total']} ({pct:.1f}%)")
    return lines


async def main() -> int:
    parser = argparse.ArgumentParser(description="AegisProtocol claim evaluation harness")
    parser.add_argument("--limit", type=int, default=None, help="Max number of claims to evaluate")
    parser.add_argument("--pause-seconds", type=float, default=0.0, help="Seconds to pause between claims")
    parser.add_argument("--judge-variant", choices=["baseline", "structured", "structured_medium"], default="baseline", help="Judge variant to use")
    parser.add_argument("--tier-report", action="store_true", help="Print per-tier accuracy breakdown")
    args = parser.parse_args()

    os.environ["JUDGE_VARIANT"] = args.judge_variant
    get_settings.cache_clear()

    _require_live_keys()

    claims = _load_claims(args.limit)
    if not claims:
        print("No claims found in eval/claims.jsonl", file=sys.stderr)
        return 2

    print(f"Eval: {len(claims)} claims, judge_variant={args.judge_variant}")
    print(f"{'='*70}")

    results = []
    for i, claim in enumerate(claims, 1):
        print(f"[{i}/{len(claims)}] {claim['claim'][:60]}...", end=" ")
        result = await _eval_one_claim(claim, args.judge_variant)
        results.append(result)
        print(f"  -> {result.get('verdict', 'ERROR')} (expected: {result.get('expected')})", end="")
        if result.get("status") == "FAIL":
            print(f"  MISMATCH: expected {result.get('expected')}, got {result.get('verdict')}")
        elif args.judge_variant != "baseline":
            print(f"  (raw_confidence={result.get('raw_confidence')}, confidence={result.get('confidence')})")
        if args.pause_seconds > 0:
            await asyncio.sleep(args.pause_seconds)

    # Summary
    total = len(results)
    passed = sum(1 for r in results if r["status"] == "PASS")
    failed = total - passed

    print(f"\n{'='*70}")
    print(f"EVAL SUMMARY: {passed}/{total} passed ({100.0 * passed / total:.1f}%)")
    if failed > 0:
        print("FAILURES:")
        for r in results:
            if r["status"] == "FAIL":
                print(f"  - id={r.get('id')} {r['claim'][:60]}... expected={r['expected']}, got={r['verdict']}")
            elif r["status"] == "ERROR":
                print(f"  - id={r.get('id')} {r['claim'][:60]}... ERROR: {r.get('error', 'unknown')}")

    if args.tier_report:
        print(f"\n{'='*70}")
        print("TIER REPORT (by evidence tier composition)")
        print(f"{'='*70}")
        for line in _format_tier_report(results):
            print(line)

    return 0 if failed == 0 else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
