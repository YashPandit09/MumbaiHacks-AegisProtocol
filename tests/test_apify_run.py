"""Tests for Apify Run model handling (L2).

Verifies that personal_agent.py and trending_agent.py read Run model
attributes (status, status_message, default_dataset_id) instead of dict
keys, treat quota/limit failures as "failed: apify_quota_exceeded", other
failed statuses as "failed: apify_run_error", and never leak raw exception
text into the response. All Apify calls are faked — no real network.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass

import pytest

from backend.agents.personal_agent import PersonalWatchAgent
from backend.agents.trending_agent import TrendingAgent


@dataclass
class FakeRun:
    """Fake Apify Run model object (not a dict)."""

    status: str
    status_message: str | None = None
    default_dataset_id: str | None = None
    actor_task_id: str | None = None


class _FakeListItems:
    def __init__(self, items):
        self.items = items or []


class _FakeDataset:
    def __init__(self, items):
        self._items = items or []

    def list_items(self):
        return _FakeListItems(self._items)


class _FakeRunClient:
    def __init__(self, run):
        self.run = run

    def wait_for_finish(self, **kwargs):
        return self.run


class _FakeActor:
    def __init__(self, run):
        self.run = run

    def call(self, **kwargs):
        return self.run


class _FakeApifyClient:
    """Fake ApifyClient returning canned Run objects / dataset items."""

    def __init__(self, run=None, dataset_items=None):
        self._run = run
        self._dataset_items = dataset_items or []

    def actor(self, actor_id):
        return _FakeActor(self._run)

    def run(self, run_id):
        return _FakeRunClient(self._run)

    def dataset(self, dataset_id):
        return _FakeDataset(self._dataset_items)


def _make_agent_with_fake_apify(agent_cls, run=None, dataset_items=None):
    agent = agent_cls.__new__(agent_cls)
    agent.apify_client = _FakeApifyClient(run, dataset_items)
    agent.client = agent.apify_client  # TrendingAgent uses self.client
    # TrendingAgent / PersonalWatchAgent __init__ would normally set more attrs;
    # only the apify client is needed here.
    return agent


def _run_ok():
    return FakeRun(status="SUCCEEDED", default_dataset_id="ds1", actor_task_id="at1")


def _run_quota_exceeded():
    return FakeRun(
        status="FAILED",
        status_message="Monthly run limit exceeded per user",
        default_dataset_id="ds1",
        actor_task_id="at1",
    )


def _run_error():
    return FakeRun(status="FAILED", status_message="some internal error", default_dataset_id="ds1", actor_task_id="at1")


# ---------------------------------------------------------------------------
# PersonalWatchAgent.search_social_mentions
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_personal_social_mentions_success():
    agent = _make_agent_with_fake_apify(
        PersonalWatchAgent, run=_run_ok(), dataset_items=[{"text": "tweet 1"}]
    )
    mentions, status = await asyncio.to_thread(
        agent.search_social_mentions, "VIP Name", None
    )
    assert status == "ok"
    assert len(mentions) == 1
    assert mentions[0]["source"] == "Twitter"


@pytest.mark.asyncio
async def test_personal_social_mentions_quota_exceeded():
    agent = _make_agent_with_fake_apify(PersonalWatchAgent, run=_run_quota_exceeded())
    mentions, status = await asyncio.to_thread(
        agent.search_social_mentions, "VIP Name", None
    )
    assert status == "failed: apify_quota_exceeded"
    assert mentions == []


@pytest.mark.asyncio
async def test_personal_social_mentions_error_status():
    agent = _make_agent_with_fake_apify(PersonalWatchAgent, run=_run_error())
    mentions, status = await asyncio.to_thread(
        agent.search_social_mentions, "VIP Name", None
    )
    assert status == "failed: apify_run_error"
    assert mentions == []


@pytest.mark.asyncio
async def test_personal_social_mentions_empty_dataset():
    agent = _make_agent_with_fake_apify(
        PersonalWatchAgent, run=_run_ok(), dataset_items=[]
    )
    mentions, status = await asyncio.to_thread(
        agent.search_social_mentions, "VIP Name", None
    )
    assert status == "ok"
    assert mentions == []


# ---------------------------------------------------------------------------
# TrendingAgent.fetch_paparazzi / fetch_fan_wars
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_trending_paparazzi_success():
    agent = _make_agent_with_fake_apify(
        TrendingAgent, run=_run_ok(), dataset_items=[{"caption": "post 1"}]
    )
    posts, status = await asyncio.to_thread(
        agent.fetch_paparazzi, "https://instagram.com/x"
    )
    assert status == "ok"
    assert len(posts) == 1


@pytest.mark.asyncio
async def test_trending_paparazzi_quota_exceeded():
    agent = _make_agent_with_fake_apify(TrendingAgent, run=_run_quota_exceeded())
    posts, status = await asyncio.to_thread(
        agent.fetch_paparazzi, "https://instagram.com/x"
    )
    assert status == "failed: apify_quota_exceeded"
    assert posts == []


@pytest.mark.asyncio
async def test_trending_paparazzi_error_status():
    agent = _make_agent_with_fake_apify(TrendingAgent, run=_run_error())
    posts, status = await asyncio.to_thread(
        agent.fetch_paparazzi, "https://instagram.com/x"
    )
    assert status == "failed: apify_run_error"
    assert posts == []


@pytest.mark.asyncio
async def test_trending_fan_wars_success():
    agent = _make_agent_with_fake_apify(
        TrendingAgent, run=_run_ok(), dataset_items=[{"text": "tweet 1"}]
    )
    tweets, status = await asyncio.to_thread(
        agent.fetch_fan_wars, "#hashtag"
    )
    assert status == "ok"
    assert len(tweets) == 1


@pytest.mark.asyncio
async def test_trending_fan_wars_quota_exceeded():
    agent = _make_agent_with_fake_apify(TrendingAgent, run=_run_quota_exceeded())
    tweets, status = await asyncio.to_thread(
        agent.fetch_fan_wars, "#hashtag"
    )
    assert status == "failed: apify_quota_exceeded"
    assert tweets == []


@pytest.mark.asyncio
async def test_trending_fan_wars_empty_dataset():
    agent = _make_agent_with_fake_apify(
        TrendingAgent, run=_run_ok(), dataset_items=[]
    )
    tweets, status = await asyncio.to_thread(
        agent.fetch_fan_wars, "#hashtag"
    )
    assert status == "ok"
    assert tweets == []
