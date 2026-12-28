"""Unit tests for source tier normalization, eval CLI help, and state_report consistency."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

from backend.services.source_quality import classify_tier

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
