"""Hermetic tests for eval_claims.py quota preflight, resume checkpoint, and incomplete summary."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from backend.config import Settings
from backend.services import claim_pipeline, llm_client
from scripts import eval_claims


def _fake_get_settings(settings_obj: Settings):
    def _get():
        return settings_obj

    _get.cache_clear = lambda: None  # type: ignore[attr-defined]
    return _get


@pytest.mark.asyncio
async def test_eval_quota_stop_then_resume_without_repeating(monkeypatch, tmp_path: Path, capsys):
    """Fake pipeline hits quota at claim 5; resuming finishes 5-21 without repeating 1-4."""
    s = Settings(_env_file=None, DEMO_MODE=False, LLM_API_KEY="gsk_fake_test_key_1234567890")
    monkeypatch.setattr(eval_claims, "get_settings", _fake_get_settings(s))

    async def ok_preflight(needed: int, needed_tokens=None):
        return True, 100, f"need ~{needed} calls, provider reports 100 remaining"

    monkeypatch.setattr(llm_client, "preflight_quota", ok_preflight)

    claims = eval_claims._load_claims()
    expected_by_text = {c["claim"]: c["expected"] for c in claims}
    run1_seen: list[str] = []

    async def fake_verify_run1(text: str):
        run1_seen.append(text)
        if len(run1_seen) == 5:
            raise llm_client.LLMRateLimited("RPD exhausted", retry_after=58.0, is_daily_quota=True)
        return {
            "verdict": expected_by_text[text],
            "confidence": 0.85,
            "raw_confidence": 0.9,
            "grounded": True,
            "search_provider": "tavily",
            "evidence": [{"tier": 1}],
        }

    monkeypatch.setattr(claim_pipeline, "verify_claim_grounded", fake_verify_run1)
    ckpt = tmp_path / "results.json"
    rc1 = await eval_claims.main(["--resume", str(ckpt)])
    out1 = capsys.readouterr().out
    assert rc1 == 1
    assert "STOPPED: provider quota exhausted" in out1
    assert "INCOMPLETE: 4 of 21 evaluated" in out1
    saved = json.loads(ckpt.read_text(encoding="utf-8"))
    assert saved["evaluated"] == 4
    assert saved["incomplete"] is True

    # Resume: must skip IDs 1..4 and evaluate only 5..21 (17 calls)
    run2_seen: list[str] = []

    async def fake_verify_run2(text: str):
        run2_seen.append(text)
        return {
            "verdict": expected_by_text[text],
            "confidence": 0.85,
            "raw_confidence": 0.9,
            "grounded": True,
            "search_provider": "tavily",
            "evidence": [{"tier": 1}],
        }

    monkeypatch.setattr(claim_pipeline, "verify_claim_grounded", fake_verify_run2)
    rc2 = await eval_claims.main(["--resume", str(ckpt)])
    out2 = capsys.readouterr().out
    assert rc2 == 0
    assert len(run2_seen) == 17
    for done_text in run1_seen[:4]:
        assert done_text not in run2_seen
    assert "INCOMPLETE" not in out2
    assert "exact=21/21 (100.0%)" in out2
    saved2 = json.loads(ckpt.read_text(encoding="utf-8"))
    assert saved2["evaluated"] == 21
    assert saved2["incomplete"] is False


@pytest.mark.asyncio
async def test_eval_preflight_aborts_when_remaining_insufficient(monkeypatch, capsys):
    s = Settings(_env_file=None, DEMO_MODE=False, LLM_API_KEY="gsk_fake_test_key_1234567890")
    monkeypatch.setattr(eval_claims, "get_settings", _fake_get_settings(s))

    async def low_preflight(needed: int, needed_tokens=None):
        return False, 5, f"need ~{needed} calls, provider reports 5 remaining"

    monkeypatch.setattr(llm_client, "preflight_quota", low_preflight)
    rc = await eval_claims.main([])
    out = capsys.readouterr().out
    assert rc == 2
    assert "need ~42 calls, provider reports 5 remaining" in out
    assert "INCOMPLETE: 0 of 21 evaluated" in out
