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


_MOJIBAKE_MAP = (
    ("â€œ", "\u201c"),
    ("â€\x9d", "\u201d"),
    ("â€™", "\u2019"),
    ("â€˜", "\u2018"),
    ("â€“", "\u2013"),
    ("â€”", "\u2014"),
    ("â€¦", "\u2026"),
)


def _fix_mojibake(text: object) -> str:
    """Repair common UTF-8-decoded-as-cp1252 punctuation in WELFake headlines."""
    s = str(text or "")
    if "â€" not in s:
        return s
    for bad, good in _MOJIBAKE_MAP:
        s = s.replace(bad, good)
    return s


def _load_sample() -> List[Dict[str, str]]:
    """Load the pre-sampled dashboard claims from the gzip-compressed JSONL file.

    WELFake encodes 0 = reliable (True) and 1 = fake (False). Malformed rows
    with any other label are skipped.
    """
    label_map = {"0": "True", "1": "False"}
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
                raw_label = str(obj.get("label", "")).strip()
                verdict = label_map.get(raw_label)
                if verdict is None:
                    continue
                items.append(
                    {"claim": _fix_mojibake(obj.get("claim", "")).strip(), "label": verdict}
                )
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


def get_dashboard_claims_cached(
    n: int = 15, ttl_seconds: int = CACHE_TTL_SECONDS
) -> List[Dict[str, str]]:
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


def get_dashboard_claims_rotating(
    n: int = 15, ttl_seconds: int = CACHE_TTL_SECONDS
) -> List[Dict[str, str]]:
    """Return a random sample of claims (alias for get_dashboard_claims_cached)."""
    return get_dashboard_claims_cached(n=n, ttl_seconds=ttl_seconds)
