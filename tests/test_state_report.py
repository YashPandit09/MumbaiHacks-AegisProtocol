"""Hermetic test that scripts/state_report.py runs and prints all section headers."""

import os
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent


def test_state_report_runs_and_prints_all_sections() -> None:
    """test_state_report.py runs and prints all section headers."""
    env = {**os.environ, "STATE_REPORT_NESTED": "1"}
    result = subprocess.run(
        [sys.executable, "scripts/state_report.py"],
        capture_output=True,
        text=True,
        timeout=60,
        cwd=REPO_ROOT,
        env=env,
    )
    assert result.returncode == 0, f"state_report.py failed: {result.stderr}"
    output = result.stdout
    required_sections = [
        "A) GIT STATUS / LOG / BRANCH / REMOTE",
        "B) EFFECTIVE SETTINGS",
        "C) STRICT JSON SCHEMA FOR JudgeVerdictSchema + SCHEMA WALK",
        "D) LLM CAPABILITIES + EFFECTIVE JSON MODE",
        "E) SOURCE TIER TABLE",
        "F) DEMO: CONFIDENCE LOGIC WITH FAKE SOURCES",
        "G) PYTEST SUMMARY",
        "H) EVAL CHECK",
    ]
    missing = [s for s in required_sections if s not in output]
    assert not missing, f"state_report.py missing sections: {missing}"
