"""Regression tests for backend/db/database.py fallback client bug and UTC timestamps."""

from __future__ import annotations

from datetime import datetime, timezone
from types import SimpleNamespace

from backend.db import database as db


class _MissingColFallbackSupabase:
    """Fails once when optional columns are sent, then succeeds on core-column fallback."""

    def __init__(self, reject_keys: set[str]) -> None:
        self.reject_keys = reject_keys
        self.calls: list[tuple[str, dict]] = []

    def table(self, name: str):
        parent = self

        class _Q:
            def __init__(self) -> None:
                self._payload: dict = {}

            def update(self, payload: dict):
                self._payload = dict(payload)
                return self

            def insert(self, payload: dict):
                self._payload = dict(payload)
                return self

            def eq(self, *_args, **_kwargs):
                return self

            def execute(self):
                parent.calls.append((name, dict(self._payload)))
                if any(k in self._payload for k in parent.reject_keys):
                    raise Exception("column does not exist in schema cache")
                return SimpleNamespace(data=[{"id": "row-1", **self._payload}])

        return _Q()


def test_update_claim_final_result_fallback_uses_sb(monkeypatch):
    fake = _MissingColFallbackSupabase({"search_provider", "grounded"})
    monkeypatch.setattr(db, "_get_supabase", lambda: fake)
    db._missing_claim_cols_warned = False

    row = db.update_claim_final_result(
        "claim-1",
        "True",
        0.9,
        "Low",
        "ok",
        search_provider="tavily",
        grounded=True,
    )
    assert row["id"] == "row-1"
    assert len(fake.calls) == 2
    assert "search_provider" not in fake.calls[1][1]
    assert "grounded" not in fake.calls[1][1]


def test_insert_evidence_bulk_fallback_uses_sb(monkeypatch):
    fake = _MissingColFallbackSupabase({"domain", "title"})
    monkeypatch.setattr(db, "_get_supabase", lambda: fake)
    db._missing_evidence_cols_warned = False

    rows = db.insert_evidence_bulk(
        "claim-1",
        [
            {
                "source_url": "https://example.org/a",
                "domain": "example.org",
                "title": "A",
                "summary": "Summary A",
                "stance": "supporting",
            }
        ],
    )
    assert len(rows) == 1
    assert rows[0]["id"] == "row-1"
    assert len(fake.calls) == 2
    assert "domain" not in fake.calls[1][1]


def test_memory_timestamps_are_timezone_aware_utc(monkeypatch):
    monkeypatch.setattr(db, "_get_supabase", lambda: None)
    db._mem_claims.clear()
    db._mem_hash_index.clear()
    db._mem_evidence.clear()

    row = db.insert_claim("h1", "text", "text")
    ts = datetime.fromisoformat(row["created_at"])
    assert ts.tzinfo is not None
    assert ts.utcoffset() == timezone.utc.utcoffset(ts)

    row2 = db.update_claim_status(row["id"], "in_progress")
    assert datetime.fromisoformat(row2["updated_at"]).tzinfo is not None

    row3 = db.update_claim_final_result(row["id"], "True", 0.9, "Low", "ok")
    assert datetime.fromisoformat(row3["updated_at"]).tzinfo is not None

    evs = db.insert_evidence_bulk(
        row["id"], [{"source_url": "https://example.org", "summary": "s", "stance": "neutral"}]
    )
    assert datetime.fromisoformat(evs[0]["created_at"]).tzinfo is not None

    ev = db.insert_evidence(row["id"], "https://example.org", "s", "neutral")
    assert datetime.fromisoformat(ev["created_at"]).tzinfo is not None
