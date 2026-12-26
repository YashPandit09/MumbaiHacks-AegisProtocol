import gzip
import json
import logging
import random
import time
from pathlib import Path
from typing import Dict, List

logger = logging.getLogger(__name__)

DATA_DIR = Path(__file__).resolve().parent.parent / "data"
SAMPLE_PATH = DATA_DIR / "dashboard_sample.jsonl.gz"
CACHE_TTL_SECONDS = 60


def _load_sample() -> List[Dict[str, str]]:
    """Load the pre-sampled dashboard claims from the gzip-compressed JSONL file."""
    items: List[Dict[str, str]] = []
    if not SAMPLE_PATH.exists():
        logger.warning(f"[DashboardLoader] {SAMPLE_PATH} not found; returning empty list")
        return items
    with gzip.open(SAMPLE_PATH, "rt", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                obj = json.loads(line)
                items.append({"claim": obj.get("claim", ""), "label": str(obj.get("label", ""))})
            except json.JSONDecodeError as exc:
                logger.warning(f"[DashboardLoader] Skipping malformed line: {exc}")
    return items


_CLAIM_CACHE: List[Dict[str, str]] = []
_CACHE_AT: float = 0.0


def load_random_dashboard_claims(n: int = 15) -> List[Dict[str, str]]:
    """Load a random sample of dashboard claims (no caching)."""
    data = _load_sample()
    if not data:
        return []
    if len(data) > n:
        return random.sample(data, n)
    return data[:]


def get_dashboard_claims_cached(n: int = 15, ttl_seconds: int = CACHE_TTL_SECONDS) -> List[Dict[str, str]]:
    """Return a random sample of dashboard claims.

    Results are cached for ``ttl_seconds`` seconds to avoid repeated file reads.
    """
    global _CLAIM_CACHE, _CACHE_AT
    now = time.time()
    if _CLAIM_CACHE and (now - _CACHE_AT) < ttl_seconds:
        logger.info(f"[DashboardLoader] Using cached dashboard claims ({len(_CLAIM_CACHE)})")
        if len(_CLAIM_CACHE) > n:
            return random.sample(_CLAIM_CACHE, n)
        return _CLAIM_CACHE[:]

    data = _load_sample()
    if not data:
        return []
    if len(data) > n:
        data = random.sample(data, n)
    _CLAIM_CACHE = data
    _CACHE_AT = now
    return data


def get_dashboard_claims_rotating(n: int = 15, ttl_seconds: int = CACHE_TTL_SECONDS) -> List[Dict[str, str]]:
    """Return a random sample of claims (alias for get_dashboard_claims_cached)."""
    return get_dashboard_claims_cached(n=n, ttl_seconds=ttl_seconds)
