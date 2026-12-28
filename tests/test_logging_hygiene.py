"""Logging hygiene tests (E1).

- backend/ must not contain `print(` outside `if __name__ == "__main__"` blocks
- A 200-character claim must never appear in full at INFO log level
- Every log line emitted during a request carries a request id
"""

from __future__ import annotations

import logging
import re
from pathlib import Path

import pytest

from backend.config import RequestIdFilter, get_request_id, set_request_id, reset_request_id
from backend.agents.claim_ingestion_agent import ClaimIngestionAgent

BACKEND_DIR = Path(__file__).resolve().parent.parent / "backend"

_MAIN_BLOCK_RE = re.compile(r"^if __name__ == \"__main__\":\s*$", re.MULTILINE)


def _print_lines_outside_main(path: Path) -> list[tuple[int, str]]:
    """Return (line_no, line) for print() calls outside __main__ blocks."""
    text = path.read_text(errors="ignore")
    lines = text.split("\n")
    in_main = False
    main_indent = None
    results: list[tuple[int, str]] = []
    for i, line in enumerate(lines, start=1):
        stripped = line.strip()
        if _MAIN_BLOCK_RE.match(line):
            in_main = True
            main_indent = len(line) - len(line.lstrip())
            continue
        if in_main:
            # Leaving the __main__ block: a non-empty line dedented to <= main_indent
            if stripped and (len(line) - len(line.lstrip())) <= main_indent:
                in_main = False
                main_indent = None
        if "print(" in line and not in_main:
            results.append((i, line.strip()))
    return results


def test_no_print_outside_main_block():
    """E1: backend/ must not contain print() outside __main__ blocks."""
    offenders: list[str] = []
    for py_file in BACKEND_DIR.rglob("*.py"):
        for line_no, line in _print_lines_outside_main(py_file):
            offenders.append(f"{py_file.relative_to(BACKEND_DIR.parent)}:{line_no}: {line}")
    assert not offenders, "print() found outside __main__ blocks:\n" + "\n".join(offenders)


@pytest.mark.asyncio
async def test_claim_text_not_in_full_at_info(caplog):
    """E1: a 200-char claim is logged only as hash + first 40 chars at INFO."""
    agent = ClaimIngestionAgent()
    long_claim = "x" * 200
    with caplog.at_level(logging.INFO, logger="backend.agents.claim_ingestion_agent"):
        agent.ingest(long_claim)
    log_text = "\n".join(r.getMessage() for r in caplog.records)
    # Full claim text must NOT appear in INFO logs
    assert long_claim not in log_text, "Full 200-char claim leaked into INFO logs"
    # Hash + preview should appear
    import hashlib

    claim_hash = hashlib.sha256(long_claim.encode("utf-8")).hexdigest()
    assert claim_hash in log_text
    assert long_claim[:40] in log_text


def test_request_id_propagated_during_request():
    """E1: request id is present on log records during a request context."""
    set_request_id("test-req-id-123")
    try:
        assert get_request_id() == "test-req-id-123"
        # A log record emitted while a request id is set carries it
        record = logging.LogRecord(
            name="test",
            level=logging.INFO,
            pathname="",
            lineno=0,
            msg="test message",
            args=(),
            exc_info=None,
        )
        RequestIdFilter().filter(record)
        assert record.request_id == "test-req-id-123"
    finally:
        reset_request_id()
    assert get_request_id() == "-"


def test_request_id_defaults_to_dash_outside_request():
    """E1: outside a request, request id defaults to '-'."""
    reset_request_id()
    assert get_request_id() == "-"
