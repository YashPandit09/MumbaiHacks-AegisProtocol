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
  * Canonical domain / URL helpers for dedupe and confidence-cap computation
    (H1): subdomain normalization (www., m., amp., mobile.), public-suffix aware
    registrable-domain comparison, and URL canonicalization (strip fragment,
    tracking query params, trailing /amp, trailing slashes).

Lists live as data (JSON under backend/data/), not code.
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any, Dict, List

from backend.config import get_settings

logger = logging.getLogger(__name__)

DATA_DIR = Path(__file__).resolve().parent.parent / "data"
SOURCE_QUALITY_DATA_PATH = DATA_DIR / "source_quality.json"

# ---------------------------------------------------------------------------
# H1: Canonical domain / URL helpers for dedupe and confidence-cap computation
# ---------------------------------------------------------------------------

# Subdomains to strip when computing the canonical domain.
_CANONICAL_SUBDOMAINS = ("www.", "m.", "amp.", "mobile.")

# Multi-part public suffixes (registrable domain = label + suffix).
# Handled explicitly so we don't need a runtime public-suffix list download.
_PUBLIC_SUFFIXES = (
    "co.in",
    "org.in",
    "co.uk",
    "com.au",
    "co.nz",
    "org.uk",
    "ac.in",
    "gov.in",
    "nic.in",
    "edu.in",
    "co.za",
    "org.za",
    "net.in",
)

# Query params that are tracking / noise and should be stripped for URL canonicalization.
_TRACKING_QUERY_PARAMS = frozenset(
    {
        "utm_source",
        "utm_medium",
        "utm_campaign",
        "utm_term",
        "utm_content",
        "fbclid",
        "gclid",
        "ref",
        "amp",
        "utm_id",
        "utm_sid",
    }
)


def canonical_domain(domain: str) -> str:
    """Return the canonical form of a domain.

    Steps:
      1. Lowercase and strip whitespace.
      2. Strip leading subdomains (www., m., amp., mobile.) repeatedly.
      3. Return the result (registrable-domain comparison via public-suffix
         helper is done by callers when needed).

    Examples:
        "www.cnbctv18.com"  -> "cnbctv18.com"
        "amp.cnbctv18.com"  -> "cnbctv18.com"
        "m.facebook.com"    -> "facebook.com"
        "cnbctv18.com"      -> "cnbctv18.com"
    """
    d = (domain or "").lower().strip()
    # Strip known subdomains repeatedly (e.g. www.m.amp.example.com)
    changed = True
    while changed:
        changed = False
        for sub in _CANONICAL_SUBDOMAINS:
            if d.startswith(sub):
                d = d[len(sub) :]
                changed = True
                break
    return d


def registrable_domain(domain: str) -> str:
    """Return the registrable domain (effective TLD + one label).

    Uses a small bundled public-suffix list so that multi-part suffixes like
    co.in, org.in, co.uk, com.au are handled without a runtime download.

    Examples:
        "www.cnbctv18.com"  -> "cnbctv18.com"
        "something.co.in"   -> "something.co.in"
        "bbc.co.uk"         -> "bbc.co.uk"
        "x.y.z.com"         -> "z.com"
    """
    d = canonical_domain(domain)
    parts = d.split(".")
    if len(parts) <= 2:
        return d
    # Check if the last two parts form a known multi-part suffix
    suffix = ".".join(parts[-2:])
    if suffix in _PUBLIC_SUFFIXES and len(parts) >= 3:
        return ".".join(parts[-3:])
    return ".".join(parts[-2:])


def canonical_url(url: str) -> str:
    """Return the canonical form of a URL for dedupe.

    Steps:
      1. Strip fragment (#...).
      2. Strip tracking / noise query params.
      3. Strip trailing /amp or /amp/ path segment.
      4. Strip trailing slashes.
      5. Lowercase scheme and host.

    Examples:
        "https://www.cnbctv18.com/news/foo/amp?utm_source=x#section"
        -> "https://cnbctv18.com/news/foo"
    """
    if not url:
        return url

    # Strip fragment
    url = url.split("#", 1)[0]

    # Split scheme://rest
    if "://" in url:
        scheme, rest = url.split("://", 1)
        scheme = scheme.lower()
    else:
        scheme, rest = "", url

    # Split host[:port]/path?query
    if "/" in rest:
        host_port, path_query = rest.split("/", 1)
    else:
        host_port, path_query = rest, ""

    if "?" in path_query:
        path, query = path_query.split("?", 1)
    else:
        path, query = path_query, ""

    # Parse and filter query params
    kept_params = []
    if query:
        for param in query.split("&"):
            if "=" in param:
                key = param.split("=", 1)[0].lower()
            else:
                key = param.lower()
            if key not in _TRACKING_QUERY_PARAMS:
                kept_params.append(param)

    host = host_port.lower().strip()
    # Strip known subdomains from host for canonical comparison
    host = canonical_domain(host)

    new_path = path
    # Strip trailing /amp or /amp/ segment
    parts = [p for p in new_path.split("/") if p]
    while parts and parts[-1].lower() == "amp":
        parts.pop()
    new_path = "/".join(parts)

    new_query = "&".join(kept_params)

    # Reassemble
    result = f"{scheme}://{host}" if scheme else host
    if new_path:
        result += f"/{new_path}"
    if new_query:
        result += f"?{new_query}"
    return result


def dedupe_by_canonical_url(items: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Dedupe a list of source dicts by canonical URL, keeping the first.

    Also caps at 2 items per canonical domain.
    """
    seen_urls: set[str] = set()
    domain_counts: dict[str, int] = {}
    result: List[Dict[str, Any]] = []
    for item in items:
        url = item.get("url", "")
        c_url = canonical_url(url)
        if c_url in seen_urls:
            continue
        domain = canonical_domain(item.get("domain", ""))
        count = domain_counts.get(domain, 0)
        if count >= 2:
            continue
        seen_urls.add(c_url)
        domain_counts[domain] = count + 1
        result.append(item)
    return result


def distinct_domains(items: List[Dict[str, Any]]) -> set[str]:
    """Return the set of canonical domains for a list of source dicts."""
    return {canonical_domain(i.get("domain", "")) for i in items if i.get("domain")}


def distinct_domains_with_tiers(items: List[Dict[str, Any]]) -> dict[str, int]:
    """Return {canonical_domain: tier} for a list of source dicts."""
    out: dict[str, int] = {}
    for i in items:
        d = canonical_domain(i.get("domain", ""))
        t = i.get("tier", 3)
        # Keep the best (lowest) tier seen for each domain
        if d not in out or t < out[d]:
            out[d] = t
    return out


def _load_source_quality_data() -> dict[str, Any]:
    """Load source quality data from JSON file, falling back to built-in defaults."""
    defaults = {
        "tier1_domains": [
            "who.int",
            "un.org",
            "rbi.org.in",
            "politifact.com",
            "snopes.com",
            "factcheck.org",
            "boomlive.in",
            "altnews.in",
            "factly.in",
            "reuters.com",
            "apnews.com",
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
_JSON_DENYLISTED_DOMAINS = set(
    canonical_domain(d) for d in _SOURCE_QUALITY_DATA.get("denylisted_domains", []) if d
)


def _parse_denylist() -> set[str]:
    """Parse SOURCE_DOMAIN_DENYLIST setting merged with source_quality.json."""
    settings = get_settings()
    raw = settings.SOURCE_DOMAIN_DENYLIST or ""
    from_settings = {canonical_domain(d) for d in raw.split(",") if d.strip()}
    return _JSON_DENYLISTED_DOMAINS | from_settings


def _parse_trusted_news() -> set[str]:
    """Parse TRUSTED_NEWS_DOMAINS setting into a set of canonical domains."""
    settings = get_settings()
    raw = settings.TRUSTED_NEWS_DOMAINS or ""
    return {canonical_domain(d) for d in raw.split(",") if d.strip()}


def _domain_matches_set(domain: str, domain_set: set[str]) -> bool:
    """Return True if canonical domain or its registrable domain is in domain_set."""
    return domain in domain_set or registrable_domain(domain) in domain_set


def _matches_tier1_tld(domain: str) -> bool:
    """Return True if domain matches any configured tier-1 TLD pattern."""
    for tld in _TIER1_TLDS:
        if tld == ".ac.":
            parts = domain.split(".")
            if (
                len(parts) >= 3
                and parts[-2] == "ac"
                and len(parts[-1]) == 2
                and parts[-1].isalpha()
            ):
                return True
        elif domain == tld.lstrip(".") or domain.endswith(tld):
            return True
    return False


def is_denylisted(domain: str) -> bool:
    """Return True if the domain (or its registrable domain) is on the denylist."""
    domain = canonical_domain(domain)
    if not domain:
        return False
    return _domain_matches_set(domain, _parse_denylist())


def classify_tier(domain: str, denylisted: bool = False) -> int:
    """Classify a domain into a quality tier (1 = highest, 3 = lowest).

    If denylisted, returns tier 3 (kept only when <2 sources would remain).
    """
    domain = canonical_domain(domain)

    if denylisted or not domain:
        return 3

    # Tier 1: explicit tier-1 domains
    if _domain_matches_set(domain, _TIER1_DOMAINS):
        return 1

    # Tier 1: government/educational TLDs (including .ac.<cc> such as .ac.uk/.ac.in)
    if _matches_tier1_tld(domain):
        return 1

    # Tier 1: trusted news domains from JSON data + TRUSTED_NEWS_DOMAINS setting
    if _domain_matches_set(domain, _TRUSTED_NEWS_DOMAINS | _parse_trusted_news()):
        return 1

    # Tier 2: configured tier-2 domains (established news / fact-checkers)
    if _domain_matches_set(domain, _TIER2_DOMAINS):
        return 2

    # Tier 3: everything else (unknown / unvetted)
    return 3


def _looks_like_news(domain: str) -> bool:
    """Heuristic: domain looks like a news organization."""
    news_indicators = (
        "news",
        "times",
        "post",
        "herald",
        "tribune",
        "gazette",
        "chronicle",
        "express",
        "independent",
        "telegraph",
        "journal",
    )
    domain_lower = domain.lower()
    return any(ind in domain_lower for ind in news_indicators)


def filter_and_rank_sources(
    sources: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Filter denylisted sources and rank by tier then recency.

    Denylisted domains are removed unless fewer than 2 sources would remain.
    In that case, denylisted sources are kept but marked tier 3.

    Before filtering, sources are deduplicated by canonical URL and capped at
    2 items per canonical domain (H1).

    Returns sources sorted by tier (ascending) then by published date (descending).
    Each source dict gets a "tier" key added.
    """
    if not sources:
        return sources

    # H1: Dedupe by canonical URL, cap at 2 items per domain
    sources = dedupe_by_canonical_url(sources)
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

    # Sort by tier (ascending), then by published date (descending, most recent first, empty last).
    kept.sort(key=lambda src: src.get("published") or "", reverse=True)
    kept.sort(key=lambda src: src.get("tier", 3))
    return kept


def max_sources_in_judge() -> int:
    """Return MAX_SOURCES_IN_JUDGE from settings."""
    settings = get_settings()
    return settings.MAX_SOURCES_IN_JUDGE


def snippet_max_chars() -> int:
    """Return SNIPPET_MAX_CHARS from settings."""
    settings = get_settings()
    return settings.SNIPPET_MAX_CHARS
