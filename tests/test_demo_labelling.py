"""Tests for synthetic demo labelling on Scout UI and agent routes."""

from __future__ import annotations

from pathlib import Path

import pytest

from backend.agents.scout_agent import ScoutAgent

REPO_ROOT = Path(__file__).resolve().parent.parent


def test_scout_demo_card_and_agents_route_use_synthetic_labels():
    html = (REPO_ROOT / "frontend" / "scout-agent.html").read_text(encoding="utf-8")
    js = (REPO_ROOT / "frontend" / "scout-agent.js").read_text(encoding="utf-8")
    agents_py = (REPO_ROOT / "backend" / "routers" / "agents.py").read_text(encoding="utf-8")

    assert "tata motors" not in html.lower()
    assert "tata motors" not in agents_py.lower()
    assert "DEMO Corp (synthetic data)" in html
    assert 'id="demoSyntheticBadge"' in html
    assert "demoBadge.textContent = 'synthetic demo'" in js


@pytest.mark.asyncio
async def test_scout_demo_payload_contains_no_real_company_names():
    res = await ScoutAgent().process_task({"ticker": "DEMO.NS"})
    assert res["demo"] is True
    assert res["source"] == "synthetic"
    assert res["ticker"] == "DEMO.NS"
    serialized = str(res).lower()
    for real_name in ("tata", "reliance", "apple", "infosys", "tcs"):
        assert real_name not in serialized, f"Found {real_name!r} in synthetic payload"
