"""Ensure scripts/ and backend/ contain no platform-specific shell commands."""

from __future__ import annotations

import re
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPT_SUFFIXES = {".py", ".sh", ".ps1", ".bat", ".cmd"}
FORBIDDEN_CMD_RE = re.compile(
    r"\b(tasklist|taskkill|wmic|powershell|cmd\s+/c|pgrep)\b",
    re.IGNORECASE,
)


def test_no_platform_specific_commands_in_scripts_or_backend():
    hits: list[str] = []
    for root_name in ("scripts", "backend"):
        root = REPO_ROOT / root_name
        for path in sorted(root.rglob("*")):
            if not path.is_file() or path.suffix.lower() not in SCRIPT_SUFFIXES:
                continue
            if "__pycache__" in path.parts:
                continue
            text = path.read_text(encoding="utf-8", errors="ignore")
            for lineno, line in enumerate(text.splitlines(), start=1):
                match = FORBIDDEN_CMD_RE.search(line)
                if match:
                    rel = path.relative_to(REPO_ROOT).as_posix()
                    hits.append(f"{rel}:{lineno}: matched {match.group(0)!r}")
    assert not hits, "Forbidden platform-specific commands found:\n" + "\n".join(hits)
