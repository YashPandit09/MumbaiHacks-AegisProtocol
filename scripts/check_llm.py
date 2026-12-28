"""Live diagnostic check for the configured LLM and Search providers.

- Lists available models from `LLM_BASE_URL` via `llm_client.list_models()`
- Verifies `LLM_MODEL` and `LLM_FALLBACK_MODEL` exist (suggests close matches if not)
- Runs one structured `generate_json` call and one `search_client` query with latencies
- Never prints secret API keys

Usage:
  python scripts/check_llm.py
"""

from __future__ import annotations

import asyncio
import difflib
import sys
import time
from pathlib import Path
from typing import List, Tuple

from pydantic import BaseModel

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from backend.config import get_settings  # noqa: E402
from backend.services.llm_client import LLMError, generate_json, list_models  # noqa: E402
from backend.services.search_client import SearchUnavailable, get_search_provider  # noqa: E402


class PingSchema(BaseModel):
    status: str


async def run_live_diagnostics() -> Tuple[List[Tuple[str, str, int, str]], int]:
    """Run live model-list, generate_json, and search checks.

    Returns:
        (rows, failure_count) where each row is (check_name, status, latency_ms, detail).
    """
    settings = get_settings()
    rows: List[Tuple[str, str, int, str]] = []
    failures = 0

    if not settings.has_llm:
        rows.append(("LLM (models.list)", "SKIP", 0, "LLM_API_KEY not configured"))
        rows.append(("LLM (generate_json)", "SKIP", 0, "LLM_API_KEY not configured"))
    else:
        available_models: List[str] = []
        t0 = time.perf_counter()
        try:
            available_models = await list_models()
            lat = int((time.perf_counter() - t0) * 1000)
            rows.append(("LLM (models.list)", "OK", lat, f"{len(available_models)} models listed"))
        except LLMError as exc:
            lat = int((time.perf_counter() - t0) * 1000)
            failures += 1
            rows.append(("LLM (models.list)", "FAIL", lat, f"{exc.error_code}: {exc.message[:60]}"))

        if available_models:
            for label, model_id in (
                ("LLM_MODEL", settings.LLM_MODEL),
                ("LLM_FALLBACK_MODEL", settings.LLM_FALLBACK_MODEL),
            ):
                if model_id in available_models:
                    rows.append((f"Model ({label})", "OK", 0, f"{model_id} available"))
                else:
                    suggestions = difflib.get_close_matches(
                        model_id, available_models, n=3, cutoff=0.3
                    )
                    hint = (
                        f"did you mean: {', '.join(suggestions)}"
                        if suggestions
                        else "no close match"
                    )
                    failures += 1
                    rows.append((f"Model ({label})", "FAIL", 0, f"{model_id} not found ({hint})"))

        t1 = time.perf_counter()
        try:
            res = await generate_json(
                'Return JSON {"status": "ok"}.',
                PingSchema,
                system="Respond with valid JSON only.",
                max_tokens=128,
            )
            lat = int((time.perf_counter() - t1) * 1000)
            rows.append(("LLM (generate_json)", "OK", lat, f"status={res.status}"))
        except LLMError as exc:
            lat = int((time.perf_counter() - t1) * 1000)
            failures += 1
            rows.append(
                ("LLM (generate_json)", "FAIL", lat, f"{exc.error_code}: {exc.message[:60]}")
            )

    # Search provider check
    provider = get_search_provider()
    if provider.name == "none":
        rows.append(("Search (none)", "SKIP", 0, "SEARCH_PROVIDER=none"))
    else:
        t2 = time.perf_counter()
        try:
            hits = await provider.search("fact check test", max_results=2)
            lat = int((time.perf_counter() - t2) * 1000)
            rows.append((f"Search ({provider.name})", "OK", lat, f"{len(hits)} results"))
        except SearchUnavailable as exc:
            lat = int((time.perf_counter() - t2) * 1000)
            failures += 1
            rows.append((f"Search ({provider.name})", "FAIL", lat, str(exc)[:60]))

    return rows, failures


def main() -> None:
    settings = get_settings()
    print(f"\nLLM & Search Live Diagnostics (base={settings.LLM_BASE_URL})")
    print("=" * 72)
    rows, failures = asyncio.run(run_live_diagnostics())
    for name, status, lat, detail in rows:
        lat_str = f"{lat}ms" if lat else "—"
        print(f"{name:<26} | {status:<5} | {lat_str:<8} | {detail}")
    print()
    if failures:
        print(f"{failures} live check(s) failed.")
        sys.exit(1)
    print("All live LLM/Search checks passed.")
    sys.exit(0)


if __name__ == "__main__":
    main()
