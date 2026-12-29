"""Unit tests for source tier normalization, eval CLI help, and state_report consistency."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

from backend.services.source_quality import classify_tier, is_denylisted

REPO_ROOT = Path(__file__).resolve().parent.parent


def test_source_tier_subdomain_and_gov_normalization():
    assert classify_tier("economictimes.indiatimes.com") == 2
    assert classify_tier("m.economictimes.indiatimes.com") == 2
    assert classify_tier("economictimes.com") == 2
    assert classify_tier("m.economictimes.com") == 2
    assert classify_tier("amp.economictimes.com") == 2
    assert classify_tier("www.m.economictimes.com") == 2
    assert classify_tier("nic.in") == 1
    assert classify_tier("foo.nic.in") == 1
    assert classify_tier("pib.gov.in") == 1
    assert classify_tier("gov.in") == 1
    assert classify_tier("foo.gov.in") == 1
    assert classify_tier("unknown.example") == 3
    assert classify_tier("facebook.com", denylisted=True) == 3


def test_ugc_denylist_and_expanded_tiers():
    for domain in (
        "vocal.media",
        "medium.com",
        "substack.com",
        "user.substack.com",
        "wordpress.com",
        "myblog.wordpress.com",
        "blogspot.com",
        "tumblr.com",
        "wixsite.com",
        "weebly.com",
        "ghost.io",
        "hubpages.com",
        "linkedin.com",
    ):
        assert is_denylisted(domain) is True, domain
        assert classify_tier(domain, denylisted=True) == 3, domain

    for t1 in (
        "gov.uk",
        "www.gov.uk",
        "service.gov.uk",
        "nhs.uk",
        "www.nhs.uk",
        "europa.eu",
        "ec.europa.eu",
        "who.int",
        "un.org",
        "nasa.gov",
        "cdc.gov",
        "pib.gov.in",
        "nic.in",
        "foo.nic.in",
    ):
        assert classify_tier(t1) == 1, t1

    for t2 in (
        "healthline.com",
        "popsci.com",
        "britannica.com",
        "nature.com",
        "science.org",
        "scientificamerican.com",
        "newscientist.com",
        "mayoclinic.org",
    ):
        assert classify_tier(t2) == 2, t2

    # Unvetted portal / unknown stays tier 3
    assert classify_tier("yahoo.com") == 3
    assert classify_tier("www.yahoo.com") == 3


def test_eval_claims_help_text_and_choices():
    proc = subprocess.run(
        [sys.executable, "scripts/eval_claims.py", "--help"],
        capture_output=True,
        text=True,
        cwd=REPO_ROOT,
        check=True,
    )
    out = proc.stdout.lower()
    assert "separate source-quality report" in out
    assert "structured_medium" not in out
