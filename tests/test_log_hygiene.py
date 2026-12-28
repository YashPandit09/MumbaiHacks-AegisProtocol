"""Tests for log hygiene (truncation, levels, HTTP client suppression) and ENABLE_DOCS default."""

from __future__ import annotations

import logging

import pytest
from fastapi.testclient import TestClient

from backend import main as backend_main
from backend.agents.scout_agent import ScoutAgent, TickerNotFound
from backend.config import Settings
from backend.log_redaction import truncate_for_log
from main import app as root_app


def test_truncate_for_log_short_and_long():
    assert truncate_for_log("AAPL") == "AAPL"
    assert truncate_for_log("A" * 20) == "A" * 20
    assert truncate_for_log("A" * 100) == f"{'A' * 20}... (len=100)"
    assert truncate_for_log(None) == ""


@pytest.mark.asyncio
async def test_invalid_ticker_agent_logged_at_warning_and_truncated(caplog):
    bad = "A" * 100
    with caplog.at_level(logging.INFO):
        with pytest.raises(TickerNotFound):
            await ScoutAgent().process_task({"ticker": bad})
    error_records = [r for r in caplog.records if r.levelno >= logging.ERROR]
    assert error_records == []
    warn_msgs = [r.getMessage() for r in caplog.records if r.levelno == logging.WARNING]
    assert any(f"{'A' * 20}... (len=100)" in m for m in warn_msgs), warn_msgs
    assert all(bad not in r.getMessage() for r in caplog.records)


def test_invalid_ticker_route_logged_at_warning_and_truncated(caplog):
    bad = "A" * 100
    client = TestClient(root_app)
    with caplog.at_level(logging.INFO):
        resp = client.post("/api/scout/analyze", json={"ticker": bad})
    assert resp.status_code == 404
    error_records = [r for r in caplog.records if r.levelno >= logging.ERROR]
    assert error_records == []
    warn_msgs = [r.getMessage() for r in caplog.records if r.levelno == logging.WARNING]
    assert any(f"{'A' * 20}... (len=100)" in m for m in warn_msgs), warn_msgs
    assert all(bad not in r.getMessage() for r in caplog.records)


def test_oversized_claim_logged_at_warning_and_truncated(caplog, monkeypatch):
    s = Settings(_env_file=None, DEMO_MODE=True, MAX_CLAIM_CHARS=50)
    monkeypatch.setattr("backend.routers.claims.get_settings", lambda: s)
    oversized = "B" * 120
    client = TestClient(root_app)
    with caplog.at_level(logging.INFO):
        resp = client.post("/api/claims/submit", json={"claim_text": oversized})
    assert resp.status_code == 422
    assert resp.json()["detail"]["code"] == "claim_too_long"
    error_records = [r for r in caplog.records if r.levelno >= logging.ERROR]
    assert error_records == []
    warn_msgs = [r.getMessage() for r in caplog.records if r.levelno == logging.WARNING]
    assert any(f"{'B' * 20}... (len=120)" in m for m in warn_msgs), warn_msgs
    assert all(oversized not in r.getMessage() for r in caplog.records)


def test_http_loggers_suppressed_in_production():
    names = ("httpx", "httpx2", "httpcore")
    orig_levels = {n: logging.getLogger(n).level for n in names}
    try:
        for n in names:
            logging.getLogger(n).setLevel(logging.INFO)
        backend_main.apply_log_levels(Settings(_env_file=None, ENVIRONMENT="development"))
        for n in names:
            assert logging.getLogger(n).level == logging.INFO

        backend_main.apply_log_levels(Settings(_env_file=None, ENVIRONMENT="production"))
        for n in names:
            assert logging.getLogger(n).level == logging.WARNING
    finally:
        for n, lvl in orig_levels.items():
            logging.getLogger(n).setLevel(lvl)


def test_enable_docs_defaults_by_environment():
    assert Settings(_env_file=None, ENVIRONMENT="development").ENABLE_DOCS is True
    assert Settings(_env_file=None, ENVIRONMENT="production").ENABLE_DOCS is False
    assert Settings(_env_file=None, ENVIRONMENT="production", ENABLE_DOCS=True).ENABLE_DOCS is True
    assert (
        Settings(_env_file=None, ENVIRONMENT="development", ENABLE_DOCS=False).ENABLE_DOCS is False
    )
