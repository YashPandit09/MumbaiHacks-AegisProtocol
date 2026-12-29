#!/usr/bin/env python3
"""Make exactly ONE tiny live chat completion and print rate-limit headers only.

Never prints response body, prompts, Authorization headers, or unrelated headers.
Refuses to run in DEMO_MODE or when LLM_API_KEY is missing/placeholder.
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

from backend.config import get_settings  # noqa: E402
from backend.services import llm_client  # noqa: E402


def filter_rate_limit_headers(headers: Any) -> dict[str, str]:
    """Keep strictly retry-after and x-ratelimit-* headers (case-insensitive)."""
    if not headers:
        return {}
    kept: dict[str, str] = {}
    for k, v in headers.items():
        lk = str(k).lower()
        if lk == "retry-after" or lk.startswith("x-ratelimit-"):
            kept[lk] = str(v)
    return dict(sorted(kept.items()))


async def fetch_rate_headers(
    *,
    client: Any = None,
    model: Optional[str] = None,
) -> tuple[dict[str, str], dict[str, Any]]:
    """Run one tiny completion and return (filtered_headers, parsed_rate_info)."""
    settings = get_settings()
    target_model = model or settings.LLM_MODEL
    own_client = client is None
    active_client = client or llm_client.make_async_client()
    raw_headers: dict[str, Any] = {}
    try:
        try:
            resp, raw_headers = await llm_client._create_completion_with_headers(
                active_client,
                model=target_model,
                messages=[{"role": "user", "content": "ok"}],
                max_completion_tokens=16,
            )
            if not raw_headers:
                raw_headers = dict(getattr(resp, "headers", None) or {})
        except Exception as exc:  # noqa: BLE001
            exc_resp = getattr(exc, "response", None)
            exc_headers = getattr(exc_resp, "headers", None) if exc_resp is not None else None
            if exc_headers:
                raw_headers = dict(exc_headers)
            else:
                raise
    finally:
        if own_client:
            try:
                await active_client.close()
            except Exception:
                pass

    filtered = filter_rate_limit_headers(raw_headers)
    parsed = llm_client._extract_rate_limit_headers(filtered)
    return filtered, parsed


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="Send ONE tiny LLM completion and print only retry-after / x-ratelimit-* headers"
    )
    parser.add_argument(
        "--model",
        type=str,
        default=None,
        help="Override LLM_MODEL for this single probe call",
    )
    args = parser.parse_args(argv)

    settings = get_settings()
    if settings.DEMO_MODE:
        print("ERROR: show_rate_headers refuses to run in DEMO_MODE=true.", file=sys.stderr)
        return 2
    if not settings.has_llm:
        print("ERROR: LLM_API_KEY is missing or a placeholder.", file=sys.stderr)
        return 2

    filtered, parsed = asyncio.run(fetch_rate_headers(model=args.model))
    if not filtered:
        print("(no retry-after or x-ratelimit-* headers returned)")
    else:
        for k, v in filtered.items():
            print(f"{k}: {v}")
    print(f"parsed: {json.dumps(parsed, sort_keys=True)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
