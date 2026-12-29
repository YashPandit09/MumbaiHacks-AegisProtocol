"""Hermetic fake-pipeline tests for scripts/verify_all.py Section 5."""

from __future__ import annotations

import argparse
import json
from types import SimpleNamespace

import main as root_main
from backend.config import Settings, get_settings
from backend.db import database as db_mod
from backend.routers import agents as agents_mod
from backend.routers import claims as claims_mod
from backend.services import llm_client
from scripts import verify_all


def _resp(status_code: int, payload: dict):
    return SimpleNamespace(
        status_code=status_code,
        json=lambda: payload,
        text=json.dumps(payload),
        headers={"content-type": "application/json"},
    )


def test_section5_survives_failed_rate_limited_and_none_confidence(monkeypatch, capsys):
    """Section 5 must record FAIL lines without TypeError and keep summary rows balanced."""
    verify_all.RESULTS.clear()
    monkeypatch.setattr(verify_all, "_section5_preconditions", lambda: (True, "ok"))
    monkeypatch.setattr(verify_all.time, "sleep", lambda _s: None)

    async def fake_preflight(needed: int, needed_tokens=None):
        assert needed == verify_all.SECTION_5_ESTIMATED_LLM_CALLS
        return True, 50, f"need ~{needed} calls, provider reports 50 remaining"

    monkeypatch.setattr(llm_client, "preflight_quota", fake_preflight)

    s = Settings(_env_file=None, LLM_API_KEY="gsk_fake_test_key_1234567890", DEMO_MODE=False)
    monkeypatch.setattr(db_mod, "_get_supabase", lambda: None)
    monkeypatch.setattr(claims_mod, "get_settings", lambda: s)
    monkeypatch.setattr(agents_mod, "get_settings", lambda: s)
    monkeypatch.setattr(root_main, "get_settings", lambda: s)
    monkeypatch.setattr(claims_mod, "process_claim", lambda cid: None)

    claim_rows: dict[str, dict] = {}
    seen_cids: dict[str, str] = {}
    submit_count = 0

    from fastapi.testclient import TestClient

    orig_post = TestClient.post
    orig_get = TestClient.get

    def fake_post(self, url, *args, **kwargs):
        nonlocal submit_count
        if url == "/api/claims/submit":
            submit_count += 1
            text = (kwargs.get("json") or {}).get("claim_text", "")
            # Claim 2 returns HTTP 429 (rate-limited)
            if submit_count == 2:
                return _resp(
                    429,
                    {"detail": {"code": "llm_rate_limited", "error": "RPD exhausted"}},
                )
            if text in seen_cids:
                return _resp(
                    200, {"claim_id": seen_cids[text], "status": "completed", "is_new": False}
                )
            cid = f"fake-cid-{submit_count}"
            seen_cids[text] = cid
            if submit_count == 1:
                # Claim 1 ended failed with confidence=None
                claim_rows[cid] = {
                    "claim_id": cid,
                    "claim_text": text,
                    "status": "failed",
                    "verdict": None,
                    "confidence": None,
                    "error_message": "Verification failed (llm_rate_limited): RPD exhausted",
                    "evidence": [],
                }
            else:
                # Claim 3 completed normally
                claim_rows[cid] = {
                    "claim_id": cid,
                    "claim_text": text,
                    "status": "completed",
                    "verdict": "False",
                    "confidence": 0.85,
                    "grounded": True,
                    "search_provider": "tavily",
                    "evidence": [
                        {
                            "stance": "refuting",
                            "domain": "who.int",
                            "source_url": "https://who.int/fact",
                        }
                    ],
                }
            return _resp(200, {"claim_id": cid, "status": "pending", "is_new": True})
        if url == "/api/scout/analyze":
            ticker = (kwargs.get("json") or {}).get("ticker", "")
            if ticker == "DEMO.NS":
                return _resp(200, {"demo": True, "source": "synthetic"})
            return _resp(200, {"market_data_available": True, "current_price": 123.4})
        if url in ("/api/trending/scan", "/api/personal/scan"):
            return _resp(200, {"ok": True})
        return orig_post(self, url, *args, **kwargs)

    def fake_get(self, url, *args, **kwargs):
        if url.startswith("/api/claims/fake-cid-"):
            cid = url.rsplit("/", 1)[-1]
            return _resp(200, claim_rows[cid])
        return orig_get(self, url, *args, **kwargs)

    monkeypatch.setattr(TestClient, "post", fake_post)
    monkeypatch.setattr(TestClient, "get", fake_get)

    args = argparse.Namespace(judge_variant="baseline", verbose=False, skip_quota_check=False)
    verify_all.section_5_live_e2e(live=True, args=args)

    # Restore settings cache safety
    get_settings.cache_clear()
    out = capsys.readouterr().out
    assert "RPD exhausted" in out
    assert "Submit returned 429" in out
    assert "verdict=False confidence=0.85" in out

    sec5 = [r for r in verify_all.RESULTS if r["section"] == "5"]
    pass_n = sum(1 for r in sec5 if r["status"] == "PASS")
    fail_n = sum(1 for r in sec5 if r["status"] == "FAIL")
    assert fail_n == 2
    assert pass_n >= 9
    assert len(sec5) == pass_n + fail_n + sum(
        1 for r in sec5 if r["status"] not in ("PASS", "FAIL")
    )


def test_section5_aborts_on_insufficient_quota(monkeypatch, capsys):
    verify_all.RESULTS.clear()
    monkeypatch.setattr(verify_all, "_section5_preconditions", lambda: (True, "ok"))

    async def low_quota(needed: int, needed_tokens=None):
        return False, 2, f"need ~{needed} calls, provider reports 2 remaining"

    monkeypatch.setattr(llm_client, "preflight_quota", low_quota)
    args = argparse.Namespace(judge_variant="baseline", verbose=False, skip_quota_check=False)
    verify_all.section_5_live_e2e(live=True, args=args)
    out = capsys.readouterr().out
    assert "need ~9 calls, provider reports 2 remaining" in out
    assert any(
        r["check"] == "5.1b Quota preflight" and r["status"] == "FAIL" for r in verify_all.RESULTS
    )
