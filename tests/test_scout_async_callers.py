"""Regression tests ensuring ScoutAgent.check_stock_impact is always awaited."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from backend.agents.coordinator_agent import CoordinatorAgent
from backend.routers import war_room
from scripts import verify_agents


class _FakeQuery:
    def __init__(self, table_name: str, store: dict[str, list[dict]]) -> None:
        self._table = table_name
        self._store = store
        self._payload = None

    def select(self, *_args, **_kwargs):
        return self

    def eq(self, *_args, **_kwargs):
        return self

    def gte(self, *_args, **_kwargs):
        return self

    def insert(self, payload):
        self._payload = payload
        self._store.setdefault(self._table, []).append(payload)
        return self

    def update(self, payload):
        self._payload = payload
        return self

    def execute(self):
        if self._payload is not None:
            return SimpleNamespace(data=[{**self._payload, "id": 1}])
        if self._table == "verified_threats":
            return SimpleNamespace(data=[{"id": 1, "ticker": "DEMO.NS", "current_price": 100.0}])
        return SimpleNamespace(data=[])


class _FakeSupabase:
    def __init__(self) -> None:
        self.store: dict[str, list[dict]] = {}

    def table(self, name: str) -> _FakeQuery:
        return _FakeQuery(name, self.store)


@pytest.mark.asyncio
async def test_war_room_deploy_response_awaits_check_stock_impact(monkeypatch):
    fake_sb = _FakeSupabase()
    monkeypatch.setattr(war_room.db, "get_supabase_client", lambda: fake_sb)

    async def _fake_impact(self, ticker: str):
        return {"ticker": ticker, "current_price": 123.45}

    monkeypatch.setattr(war_room.ScoutAgent, "check_stock_impact", _fake_impact)
    req = war_room.DeployResponseRequest(event_id=1, response_type="official_denial")
    resp = await war_room.deploy_response(req)
    assert resp["status"] == "success"
    assert fake_sb.store["deployed_measures"][0]["current_stock_price"] == 123.45


def test_coordinator_monitor_effectiveness_awaits_check_stock_impact(monkeypatch):
    from backend.db import database as db_mod

    monkeypatch.setattr(db_mod, "get_supabase_client", lambda: None)
    agent = CoordinatorAgent()

    async def _fake_impact(ticker: str):
        return {"ticker": ticker, "current_price": 960.0}

    monkeypatch.setattr(agent.scout, "check_stock_impact", _fake_impact)
    agent.monitor_effectiveness()
    assert agent.response_history
    assert agent.response_history[-1]["current_price"] == 960.0
    assert agent.response_history[-1]["effectiveness"] == "SUCCESS"


@pytest.mark.asyncio
async def test_verify_agents_test_scout_agent_awaits_check_stock_impact(monkeypatch):
    class _FakeScout:
        async def check_stock_impact(self, ticker: str):
            return {
                "ticker": ticker,
                "current_price": 10.0,
                "drop_percent": -1.0,
                "z_score": -0.5,
                "is_crashing": False,
            }

    monkeypatch.setattr(verify_agents, "ScoutAgent", _FakeScout)
    assert await verify_agents.test_scout_agent() is True
