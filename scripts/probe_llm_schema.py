#!/usr/bin/env python3
"""Quota-safe probe for strict json_schema support across AegisProtocol schemas.

Classifies every probe response as:
  PASS | SCHEMA_REJECTED | GENERATION_FAILED | QUOTA | AUTH | OTHER

Bisects ONLY on SCHEMA_REJECTED (never on QUOTA or GENERATION_FAILED), never
removes the sole property of an object, stops immediately on the first QUOTA
response, and enforces a hard --max-calls cap (default 12).
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path
from typing import Any, Optional

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from backend.agents.coordinator_agent import CrisisResponseSchema
from backend.agents.research_agent import DashboardExplanationSchema
from backend.config import get_settings
from backend.services import llm_client
from backend.services.claim_pipeline import JudgeVerdictSchema, SearchQueriesSchema
from backend.services.intelligence import SecurityRiskBatchSchema, SentimentBatchSchema

SCHEMAS: list[tuple[str, type]] = [
    ("judge_verdict", JudgeVerdictSchema),
    ("query_list", SearchQueriesSchema),
    ("trending", SentimentBatchSchema),
    ("personal_risk", SecurityRiskBatchSchema),
    ("explain_claim", DashboardExplanationSchema),
    ("coordinator", CrisisResponseSchema),
]

MINIMAL_PROMPTS: dict[str, tuple[str, str]] = {
    "judge_verdict": (
        "You are a fact-checking judge. Respond ONLY with valid JSON matching the schema.",
        'Claim: "Water freezes at 0C." Source 1 (who.int): Water freezes at 0 degrees Celsius at standard pressure.',
    ),
    "query_list": (
        "Generate neutral fact-checking search queries. Respond ONLY with valid JSON matching the schema.",
        'Claim: "The Pacific Ocean is the largest ocean on Earth."',
    ),
    "trending": (
        "Analyze headline sentiment. Respond ONLY with valid JSON matching the schema.",
        'Items: ["Company reports record quarterly revenue."]',
    ),
    "personal_risk": (
        "Classify security risk for public mentions. Respond ONLY with valid JSON matching the schema.",
        'VIP: "Test Entity". Mentions: ["Neutral press release announcing product launch."]',
    ),
    "explain_claim": (
        "Explain a fact-check verdict briefly. Respond ONLY with valid JSON matching the schema.",
        'Claim: "Ice floats on liquid water." Verdict: "True".',
    ),
    "coordinator": (
        "Draft a brief crisis response plan. Respond ONLY with valid JSON matching the schema.",
        'Ticker: "DEMO.NS". Z-score: -3.2. Event: "Unverified rumor circulating online."',
    ),
}

DEFAULT_JUDGE_MAX_COMPLETION_TOKENS = 2048


def _redact_message(msg: str, n: int = 200) -> str:
    """Truncate a provider message for safe logging (no secrets)."""
    cleaned = (msg or "").replace("\n", " ").strip()
    if len(cleaned) > n:
        cleaned = cleaned[: n - 3] + "..."
    return cleaned


def _extract_failed_generation(exc: Exception) -> str:
    """Pull up to 200 chars of `failed_generation` from exception body or message."""
    body = getattr(exc, "body", None)
    if isinstance(body, dict):
        err = body.get("error")
        if isinstance(err, dict) and err.get("failed_generation") is not None:
            return _redact_message(str(err["failed_generation"]), 200)
        if body.get("failed_generation") is not None:
            return _redact_message(str(body["failed_generation"]), 200)
    raw = str(exc)
    idx = raw.lower().find("failed_generation")
    if idx != -1:
        return _redact_message(raw[idx:], 200)
    return _redact_message(raw, 200)


def classify_probe_error(exc: Exception) -> tuple[str, str]:
    """Classify a provider exception into QUOTA | AUTH | GENERATION_FAILED | SCHEMA_REJECTED | OTHER."""
    status = getattr(exc, "status_code", None)
    msg = str(exc or "")
    lower = msg.lower()
    exc_name = type(exc).__name__.lower()

    if status == 429 or "ratelimiterror" in exc_name or "rate limit" in lower:
        return "QUOTA", _redact_message(msg, 200)
    if status in (401, 403) or "authenticationerror" in exc_name or "permissiondenied" in exc_name:
        return "AUTH", _redact_message(msg, 200)

    body = getattr(exc, "body", None)
    body_text = json.dumps(body).lower() if isinstance(body, (dict, list)) else ""
    combined = f"{lower} {body_text}"

    if status == 400 or "badrequesterror" in exc_name:
        if "failed_generation" in combined or "json_validate_failed" in combined:
            return "GENERATION_FAILED", _extract_failed_generation(exc)
        if any(
            kw in combined
            for kw in ("json_schema", "response_format", "invalid schema", "schema", "strict")
        ):
            return "SCHEMA_REJECTED", _redact_message(msg, 200)
    return "OTHER", _redact_message(msg, 200)


def _build_strict(schema: type) -> dict[str, Any]:
    """Build the exact same provider payload that llm_client.generate_json uses."""
    return llm_client._build_json_schema_format(schema)


def _variant_no_strict(schema: type) -> dict[str, Any]:
    fmt = _build_strict(schema)
    fmt["json_schema"]["strict"] = False
    return fmt


def _variant_without_property(schema: type, prop: str) -> Optional[dict[str, Any]]:
    fmt = _build_strict(schema)
    schema_dict = fmt["json_schema"]["schema"]
    props = schema_dict.get("properties", {})
    if len(props) <= 1 or prop not in props:
        return None
    required = list(schema_dict.get("required", []))
    props.pop(prop, None)
    if prop in required:
        required.remove(prop)
    schema_dict["properties"] = props
    schema_dict["required"] = required
    return fmt


def _variant_without_additional_properties(schema: type) -> dict[str, Any]:
    fmt = _build_strict(schema)

    def strip(node: Any) -> Any:
        if isinstance(node, dict):
            return {k: strip(v) for k, v in node.items() if k != "additionalProperties"}
        if isinstance(node, list):
            return [strip(v) for v in node]
        return node

    return strip(fmt)


async def _probe_once(
    client: Any,
    model: str,
    response_format: dict[str, Any],
    system_prompt: str,
    user_prompt: str,
) -> tuple[str, str]:
    """Send one completion request and return (result_class, detail)."""
    kwargs: dict[str, Any] = {
        "model": model,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
        "response_format": response_format,
        "max_completion_tokens": DEFAULT_JUDGE_MAX_COMPLETION_TOKENS,
    }
    if llm_client.is_reasoning_model(model):
        kwargs["reasoning_effort"] = "low"
    else:
        kwargs["temperature"] = 0.2

    try:
        resp = await client.chat.completions.create(**kwargs)
        choice = resp.choices[0] if getattr(resp, "choices", None) else None
        content = getattr(getattr(choice, "message", None), "content", "") or ""
        return "PASS", _redact_message(content.strip(), 80) or "ok"
    except Exception as exc:  # noqa: BLE001
        return classify_probe_error(exc)


async def run_probe_suite(
    *,
    schemas: list[tuple[str, type]],
    model: str,
    max_calls: int = 12,
    pause_seconds: float = 1.0,
    client: Any = None,
) -> tuple[list[dict[str, Any]], bool, int]:
    """Run classified probes with hard call cap, stop-on-quota, and safe bisection.

    Returns (summary_rows, stopped_on_quota, total_calls_used).
    """
    own_client = client is None
    active_client = client or llm_client.make_async_client()
    rows: list[dict[str, Any]] = []
    calls_used = 0
    stopped_on_quota = False

    async def _call(fmt: dict[str, Any], sys_p: str, usr_p: str) -> tuple[str, str]:
        nonlocal calls_used
        if calls_used > 0 and pause_seconds > 0:
            await asyncio.sleep(pause_seconds)
        calls_used += 1
        return await _probe_once(active_client, model, fmt, sys_p, usr_p)

    try:
        for name, schema in schemas:
            if calls_used >= max_calls:
                rows.append(
                    {
                        "schema": name,
                        "result": "OTHER",
                        "detail": f"skipped: --max-calls={max_calls} reached",
                        "calls": 0,
                    }
                )
                break

            sys_p, usr_p = MINIMAL_PROMPTS.get(
                name,
                (
                    "Respond ONLY with valid JSON matching the schema.",
                    "Provide a minimal valid example object.",
                ),
            )
            schema_calls = 0
            result_cls, detail = await _call(_build_strict(schema), sys_p, usr_p)
            schema_calls += 1

            if result_cls == "QUOTA":
                stopped_on_quota = True
                print(f"STOPPED: provider quota exhausted ({_redact_message(detail, 120)})")
                rows.append(
                    {
                        "schema": name,
                        "result": "QUOTA",
                        "detail": detail,
                        "calls": schema_calls,
                    }
                )
                break

            if result_cls == "SCHEMA_REJECTED" and calls_used < max_calls:
                variants: list[tuple[str, dict[str, Any]]] = [
                    ("no strict flag", _variant_no_strict(schema)),
                    (
                        "no additionalProperties (recursive)",
                        _variant_without_additional_properties(schema),
                    ),
                ]
                props = list(_build_strict(schema)["json_schema"]["schema"].get("properties", {}))
                for prop in props:
                    cand = _variant_without_property(schema, prop)
                    if cand is not None:
                        variants.append((f"without property '{prop}'", cand))

                for label, fmt in variants:
                    if calls_used >= max_calls:
                        detail = f"{detail} | bisection capped at max_calls={max_calls}"
                        break
                    b_cls, b_detail = await _call(fmt, sys_p, usr_p)
                    schema_calls += 1
                    if b_cls == "QUOTA":
                        stopped_on_quota = True
                        print(
                            f"STOPPED: provider quota exhausted ({_redact_message(b_detail, 120)})"
                        )
                        detail = f"{label}: QUOTA ({b_detail})"
                        result_cls = "QUOTA"
                        break
                    if b_cls == "PASS":
                        detail = f"rejected construct: {label}"
                        break

            rows.append(
                {
                    "schema": name,
                    "result": result_cls,
                    "detail": detail,
                    "calls": schema_calls,
                }
            )
            if stopped_on_quota:
                break
    finally:
        if own_client:
            try:
                await active_client.close()
            except Exception:
                pass

    return rows, stopped_on_quota, calls_used


def format_summary_table(rows: list[dict[str, Any]]) -> str:
    lines = [
        "| Schema | Result Class | Detail | Calls Used |",
        "|---|---|---|---|",
    ]
    for r in rows:
        detail = str(r["detail"]).replace("|", "/")
        lines.append(f"| {r['schema']} | {r['result']} | {detail} | {r['calls']} |")
    return "\n".join(lines)


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Quota-safe strict json_schema probe")
    parser.add_argument(
        "--schema",
        choices=[name for name, _ in SCHEMAS],
        default=None,
        help="Probe only the named schema",
    )
    parser.add_argument(
        "--max-calls",
        type=int,
        default=12,
        help="Hard cap on total provider calls (default: 12)",
    )
    parser.add_argument(
        "--pause-seconds",
        type=float,
        default=1.0,
        help="Seconds to sleep between calls (default: 1.0)",
    )
    parser.add_argument(
        "--skip-quota-check",
        action="store_true",
        help="Bypass the LLM quota preflight check",
    )
    args = parser.parse_args(argv)

    settings = get_settings()
    if settings.DEMO_MODE:
        print("ERROR: probe_llm_schema requires live mode (DEMO_MODE=false).", file=sys.stderr)
        return 2
    if not settings.has_llm:
        print("ERROR: LLM_API_KEY is not configured (placeholder or missing).", file=sys.stderr)
        return 2

    selected = [pair for pair in SCHEMAS if args.schema is None or pair[0] == args.schema]
    max_calls = max(1, args.max_calls)
    if selected and not args.skip_quota_check:
        q_ok, _rem, q_msg = asyncio.run(
            llm_client.preflight_quota(len(selected), needed_tokens=len(selected) * 1500)
        )
        print(f"Preflight: {q_msg}")
        if not q_ok:
            print(f"ABORTED: {q_msg}")
            return 2
    rows, stopped_on_quota, total_calls = asyncio.run(
        run_probe_suite(
            schemas=selected,
            model=settings.LLM_MODEL,
            max_calls=max_calls,
            pause_seconds=max(0.0, args.pause_seconds),
        )
    )
    print(format_summary_table(rows))
    print(f"\nTotal calls used: {total_calls}/{max_calls}")
    if stopped_on_quota:
        return 1
    return 0 if all(r["result"] == "PASS" for r in rows) else 1


if __name__ == "__main__":
    sys.exit(main())
