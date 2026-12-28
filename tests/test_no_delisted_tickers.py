"""Ensure no non-test file references the delisted TATAMOTORS ticker."""

from __future__ import annotations

import subprocess
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent


def test_no_non_test_file_mentions_tatamotors():
    proc = subprocess.run(
        ["git", "ls-files", "-z"],
        cwd=str(REPO_ROOT),
        capture_output=True,
        check=True,
    )
    hits: list[str] = []
    for raw in proc.stdout.split(b"\0"):
        if not raw:
            continue
        rel = raw.decode("utf-8", errors="replace")
        if rel.startswith("tests/"):
            continue
        path = REPO_ROOT / rel
        if not path.is_file():
            continue
        text = path.read_bytes().decode("utf-8", errors="ignore")
        for lineno, line in enumerate(text.splitlines(), start=1):
            if "tatamotors" in line.lower():
                hits.append(f"{rel}:{lineno}: {line.strip()[:100]}")
    assert not hits, "Found TATAMOTORS in non-test files:\n" + "\n".join(hits)
