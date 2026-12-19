#!/usr/bin/env python3
"""Probe whether the LLM provider accepts strict json_schema for each output schema.

Runs against LLM_MODEL with real keys. Refuses DEMO_MODE/missing keys and prints
no secrets. For each schema it sends a tiny prompt with strict json_schema and
reports PASS/FAIL with the provider message. On FAIL it bisects (removing one
property/keyword at a time, then nested definitions) to print exactly which
construct the provider rejects.

Schemas probed:
  * judge_verdict   - backend/services/claim_pipeline.JudgeVerdictSchema
  * query_list      - backend/services/claim_pipeline.SearchQueriesSchema
  * trending        - backend/services/intelligence.SentimentBatchSchema
  * personal_risk   - backend/services/intelligence.SecurityRiskBatchSchema
  * explain_claim   - backend/agents/research_agent.DashboardExplanationSchema
  * coordinator     - backend/agents/coordinator_agent.CrisisResponseSchema

Note: the defense endpoint uses generate_text (text mode), so it has no strict
schema to probe here.
"""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from backend.config import get_settings
from backend.services import llm_client
from backend.services.claim_pipeline import JudgeVerdictSchema, SearchQueriesSchema
from backend.services.intelligence import SecurityRiskBatchSchema, SentimentBatchSchema
from backend.agents.coordinator_agent import CrisisResponseSchema
from backend.agents.research_agent import DashboardExplanationSchema

SCHEMAS = [
    ("judge_verdict", JudgeVerdictSchema),
    ("query_list", SearchQueriesSchema),
    ("trending", SentimentBatchSchema),
    ("personal_risk", SecurityRiskBatchSchema),
    ("explain_claim", DashboardExplanationSchema),
    ("coordinator", CrisisResponseSchema),
]


def _redact_message(msg: str, n: int = 200) -> str:
    """Truncate a provider message for safe logging (no secrets/prompt text)."""
    cleaned = (msg or "").replace("\n", " ")
    if len(cleaned) > n:
        cleaned = cleaned[: n - 3] + "..."
    return cleaned


def _strip_unsupported(node: Any) -> Any:
    if isinstance(node, dict):
        out = {}
        for k, v in node.items():
            if k in ("minimum", "maximum", "default", "format", "pattern"):
                continue
            out[k] = _strip_unsupported(v)
        return out
    if isinstance(node, list):
        return [_strip_unsupported(item) for item in node]
    return node


def _build_strict(schema: type) -> dict:
    raw = schema.model_json_schema()
    strict = llm_client._make_strict_schema(raw)
    return _strip_unsupported(strict)


def _format_response(schema: type) -> dict:
    raw_schema = schema.model_json_schema()
    strict = llm_client._make_strict_schema(raw_schema)
    strict = _strip_unsupported(strict)
    return {
        "type": "json_schema",
        "json_schema": {
            "name": schema.__name__,
            "strict": True,
            "schema": strict,
        },
    }


async def _probe_once(model: str, response_format: dict, prompt: str):
    """Send a single completion with strict json_schema.

    Returns (ok, message_or_content).
    """
    client = llm_client.make_async_client()
    try:
        resp = await client.chat.completions.create(
            model=model,
            messages=[
                {"role": "system", "content": prompt},
                {"role": "user", "content": "{}"},
            ],
            response_format=response_format,
            temperature=0.2,
            max_tokens=64,
            reasoning_effort="low",
        )
        return True, (resp.choices[0].message.content or "").strip()
    except Exception as exc:  # noqa: BLE001
        return False, str(exc)
    finally:
        try:
            await client.close()
        except Exception:
            pass


def _variant_strict(schema: type) -> dict:
    return _build_strict(schema)


def _variant_no_additional_properties(schema: type) -> dict:
    schema_dict = _build_strict(schema)
    return _strip_unsupported(schema_dict)  # already removes additionalProperties


def _variant_no_strict(schema: type) -> dict:
    fmt = _build_strict(schema)
    fmt["json_schema"]["strict"] = False
    return fmt


def _variant_without_property(schema: type, prop: str) -> dict:
    fmt = _build_strict(schema)
    props = fmt["json_schema"]["schema"].get("properties", {})
    required = fmt["json_schema"]["schema"].get("required", [])
    props.pop(prop, None)
    if prop in required:
        required.remove(prop)
    fmt["json_schema"]["schema"]["properties"] = props
    fmt["json_schema"]["schema"]["required"] = required
    return fmt


def _variant_without_additional_properties(schema: type) -> dict:
    fmt = _build_strict(schema)

    def strip(node: Any) -> Any:
        if isinstance(node, dict):
            out = {}
            for k, v in node.items():
                if k == "additionalProperties":
                    continue
                out[k] = strip(v)
            return out
        if isinstance(node, list):
            return [strip(v) for v in node]
        return node

    return strip(fmt)


def bisect(schema: type, prompt: str, model: str):
    """Bisect a failing schema to find the rejected construct."""
    base = _build_strict(schema)
    ok, _ = asyncio.run(_probe_once(model, base, prompt))
    if ok:
        return

    print("  Bisection (finding the rejected construct):")

    variants = [
        ("no strict flag", _variant_no_strict(schema)),
        ("no additionalProperties (recursive)", _variant_without_additional_properties(schema)),
    ]
    # Remove each top-level property one at a time.
    props = list(base["json_schema"]["schema"].get("properties", {}).keys())
    for prop in props:
        variants.append((f"without property '{prop}'", _variant_without_property(schema, prop)))

    for label, fmt in variants:
        ok, msg = asyncio.run(_probe_once(model, fmt, prompt))
        marker = "PASS" if ok else "FAIL"
        print(f"    - {label}: {marker} {_redact_message(msg) if not ok else ''}")
        if ok:
            print(f"    => Rejected construct: {label}")
            return
    print("    => Could not isolate a single construct (combinations may be required).")


def probe_schema(name: str, schema: type, model: str):
    prompt = (
        "You are a helpful assistant. Respond ONLY with a valid JSON object "
        "matching the provided JSON Schema. Do not include any other text."
    )
    fmt = _build_strict(schema)
    ok, msg = asyncio.run(_probe_once(model, fmt, prompt))
    marker = "PASS" if ok else "FAIL"
    print(f"[{name}] {marker}")
    if not ok:
        print(f"    provider message: {_redact_message(msg)}")
        bisect(schema, prompt, model)


def main() -> int:
    settings = get_settings()
    if settings.DEMO_MODE:
        print("ERROR: probe_llm_schema requires live mode (DEMO_MODE=false).", file=sys.stderr)
        return 2
    if not settings.has_llm:
        print("ERROR: LLM_API_KEY is not configured (placeholder or missing).", file=sys.stderr)
        return 2

    model = settings.LLM_MODEL
    print(f"Probing strict json_schema on model={model}")
    print(f"LLM_BASE_URL={settings.LLM_BASE_URL}")
    print()

    for name, schema in SCHEMAS:
        probe_schema(name, schema, model)
        print()

    print("Probe complete.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
