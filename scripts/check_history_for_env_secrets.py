#!/usr/bin/env python3
"""Scan all git commit diffs in memory for real values present in local .env.

Reads `.env` values in memory only, never prints secret values, never places
secret values on command lines, and never writes them to disk.
"""

from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

ENV_NAME_RE = re.compile(r"(KEY|TOKEN|SECRET|PASSWORD|SID|SERVICE_ROLE)", re.IGNORECASE)
PLACEHOLDER_MARKERS = (
    "your-",
    "changeme",
    "your-project",
    "replace-me",
    "xxx",
    "example.com",
    "placeholder",
    "dummy",
    "canary",
)


def _is_placeholder(value: str) -> bool:
    v = value.strip().strip('"').strip("'").lower()
    if len(v) < 12:
        return True
    if any(m in v for m in PLACEHOLDER_MARKERS):
        return True
    if len(set(v)) == 1:
        return True
    return False


def _load_env_entries(env_path: Path) -> list[tuple[str, bytes]]:
    if not env_path.is_file():
        print("NO .env FILE FOUND")
        return []
    entries: list[tuple[str, bytes]] = []
    for raw_line in env_path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        name, raw_val = line.split("=", 1)
        name = name.strip()
        if name.startswith("export "):
            name = name[7:].strip()
        val = raw_val.strip().strip('"').strip("'")
        if not ENV_NAME_RE.search(name):
            continue
        if _is_placeholder(val):
            continue
        entries.append((name, val.encode("utf-8")))
    return entries


def main() -> int:
    repo_root = Path(__file__).resolve().parent.parent
    env_path = repo_root / ".env"
    entries = _load_env_entries(env_path)
    print(f"QUALIFYING_ENV_ENTRIES={len(entries)}")
    for name, val in entries:
        print(f"  ENTRY: {name} (len={len(val)})")

    hits: dict[str, list[str]] = {name: [] for name, _ in entries}
    if entries:
        proc = subprocess.Popen(
            ["git", "log", "--all", "-p", "--no-color", "--format=__COMMIT__:%H"],
            cwd=repo_root,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        assert proc.stdout is not None
        current_commit = ""
        matched_in_commit: set[str] = set()
        for raw_line in proc.stdout:
            if raw_line.startswith(b"__COMMIT__:"):
                current_commit = (
                    raw_line[len(b"__COMMIT__:") :].decode("ascii", "ignore").strip()[:12]
                )
                matched_in_commit.clear()
                continue
            if not raw_line.startswith((b"+", b"-")):
                continue
            for name, val_bytes in entries:
                if name in matched_in_commit:
                    continue
                if val_bytes in raw_line:
                    hits[name].append(current_commit)
                    matched_in_commit.add(name)
        stderr_bytes = proc.stderr.read() if proc.stderr else b""
        rc = proc.wait()
        if rc != 0:
            print(f"GIT_LOG_ERROR rc={rc}: {stderr_bytes.decode('utf-8', 'replace').strip()}")
            return 1

    any_hit = False
    print("\nHISTORY_MATCH_REPORT:")
    for name, _ in entries:
        commits = hits[name]
        if commits:
            any_hit = True
            print(f"  ALERT {name}: {len(commits)} commits -> {', '.join(commits)}")
        else:
            print(f"  CLEAN {name}: 0 commits")

    print("\nENV_TRACKING_CHECKS:")
    for label, cmd in (
        ("git log --all --oneline -- .env", ["git", "log", "--all", "--oneline", "--", ".env"]),
        ("git ls-files .env", ["git", "ls-files", ".env"]),
        ("git check-ignore -v .env", ["git", "check-ignore", "-v", ".env"]),
    ):
        res = subprocess.run(
            cmd, cwd=repo_root, capture_output=True, text=True, encoding="utf-8", errors="replace"
        )
        out = res.stdout.strip() or "(empty)"
        print(f"  {label}: {out}")

    return 2 if any_hit else 0


if __name__ == "__main__":
    sys.exit(main())
