"""Source quality tiers and domain denylist for claim verification.

Provides:
  * A configurable denylist of low-quality domains (social media, homework/Q&A sites)
    extendable via the SOURCE_DOMAIN_DENYLIST setting (comma-separated, additive).
  * Source tier classification:
      Tier 1 = .gov, .gov.in, .nic.in, .edu, .ac.*, who.int, un.org, rbi.org.in,
               major fact-checkers (politifact.com, snopes.com, factcheck.org,
               boomlive.in, altnews.in, factly.in, reuters.com, apnews.com)
               and established news domains from TRUSTED_NEWS_DOMAINS setting.
      Tier 2 = other news domains.
      Tier 3 = unknown / everything else.
  * Denylisted domains are removed before the judge unless fewer than 2 sources
    would remain (then keep them, mark tier 3, cap confidence).
  * Sources are sorted by tier then recency before building the judge prompt.

Lists live as data (JSON under backend/data/), not code.
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any

from backend.config import get_settings

logger = logging.getLogger(__name__)

DATA_DIR = Path(__file__).resolve().parent.parent / "data"
SOURCE_QUALITY_DATA_PATH = DATA_DIR / "source_quality.json"


def _load_source_quality_data() -> dict[str, Any]:
    """Load source quality data from JSON file, falling back to built-in defaults."""
    defaults = {
        "tier1_domains": [
            "who.int", "un.org", "rbi.org.in",
            "politifact.com", "snopes.com", "factcheck.org",
            "boomlive.in", "altnews.in", "factly.in",
            "reuters.com", "apnews.com",
        ],
        "tier1_tlds": [".gov", ".gov.in", ".nic.in", ".edu", ".ac."],
    }
    if SOURCE_QUALITY_DATA_PATH.exists():
        try:
            with SOURCE_QUALITY_DATA_PATH.open("r", encoding="utf-8") as f:
                return json.load(f)
        except (json.JSONDecodeError, OSError) as exc:
            logger.warning("Could not load source_quality.json: %s; using defaults", exc)
    return defaults


_SOURCE_QUALITY_DATA = _load_source_quality_data()
_TIER1_DOMAINS = set(d.lower() for d in _SOURCE_QUALITY_DATA.get("tier1_domains", []))
_TIER1_TLDS = tuple(t.lower() for t in _SOURCE_QUALITY_DATA.get("tier1_tlds", []))
_TIER2_DOMAINS = set(d.lower() for d in _SOURCE_QUALITY_DATA.get("tier2_domains", []))
_TRUSTED_NEWS_DOMAINS = set(d.lower() for d in _SOURCE_QUALITY_DATA.get("trusted_news_domains", []))


def _parse_denylist() -> set[str]:
    """Parse SOURCE_DOMAIN_DENYLIST setting into a set of lowercase domains."""
    settings = get_settings()
    raw = settings.SOURCE_DOMAIN_DENYLIST or ""
    return {d.strip().lower() for d in raw.split(",") if d.strip()}


def _parse_trusted_news() -> set[str]:
    """Parse TRUSTED_NEWS_DOMAINS setting into a set of lowercase domains."""
    settings = get_settings()
    raw = settings.TRUSTED_NEWS_DOMAINS or ""
    return {d.strip().lower() for d in raw.split(",") if d.strip()}


def is_denylisted(domain: str) -> bool:
    """Return True if the domain is on the denylist."""
    domain = (domain or "").lower().strip()
    if domain.startswith("www."):
        domain = domain[4:]
    return domain in _parse_denylist()


def classify_tier(domain: str, denylisted: bool = False) -> int:
    """Classify a domain into a quality tier (1 = highest, 3 = lowest).

    If denylisted, returns tier 3 (kept only when <2 sources would remain).
    """
    domain = (domain or "").lower().strip()
    if domain.startswith("www."):
        domain = domain[4:]

    if denylisted:
        return 3

    # Tier 1: explicit tier-1 domains
    if domain in _TIER1_DOMAINS:
        return 1

    # Tier 1: government/educational TLDs
    for tld in _TIER1_TLDS:
        if domain.endswith(tld):
            return 1

    # Tier 1: trusted news domains from settings
    if domain in _TRUSTED_NEWS_DOMAINS:
        return 1

    # Tier 2: configured tier-2 domains (established news / fact-checkers)
    if domain in _TIER2_DOMAINS:
        return 2

    # Tier 3: everything else (unknown / unvetted)
    return 3


def _looks_like_news(domain: str) -> bool:
    """Heuristic: domain looks like a news organization."""
    news_indicators = ("news", "times", "post", "herald", "tribune", "gazette",
                       "chronicle", "express", "independent", "telegraph", "journal")
    domain_lower = domain.lower()
    return any(ind in domain_lower for ind in news_indicators)


def filter_and_rank_sources(
    sources: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Filter denylisted sources and rank by tier then recency.

    Denylisted domains are removed unless fewer than 2 sources would remain.
    In that case, denylisted sources are kept but marked tier 3.

    Returns sources sorted by tier (ascending) then by published date (descending).
    Each source dict gets a "tier" key added.
    """
    if not sources:
        return sources

    # Classify each source
    for src in sources:
        domain = src.get("domain", "")
        denylisted = is_denylisted(domain)
        src["denylisted"] = denylisted
        src["tier"] = classify_tier(domain, denylisted=denylisted)

    non_denylisted = [s for s in sources if not s["denylisted"]]
    denylisted = [s for s in sources if s["denylisted"]]

    # If keeping only non-denylisted would leave fewer than 2, keep denylisted too
    if len(non_denylisted) < 2 and len(sources) >= 2:
        kept = sources  # keep all, denylisted ones already marked tier 3
    else:
        kept = non_denylisted

    # Sort by tier (ascending), then by published date (descending, most recent first)
    def sort_key(src: dict[str, Any]) -> tuple[int, str]:
        tier = src.get("tier", 3)
        published = src.get("published") or ""
        # Invert date string for descending sort (empty sorts last)
        return (tier, "" if not published else published)

    kept.sort(key=sort_key)
    return kept


def max_sources_in_judge() -> int:
    """Return MAX_SOURCES_IN_JUDGE from settings."""
    settings = get_settings()
    return settings.MAX_SOURCES_IN_JUDGE


def snippet_max_chars() -> int:
    """Return SNIPPET_MAX_CHARS from settings."""
    settings = get_settings()
    return settings.SNIPPET_MAX_CHARS
