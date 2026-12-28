"""Validation tests for hardened CI workflow and Dependabot configuration."""

from __future__ import annotations

from pathlib import Path

import yaml

REPO_ROOT = Path(__file__).resolve().parent.parent


def test_ci_workflow_hardening():
    wf_path = REPO_ROOT / ".github" / "workflows" / "ci.yml"
    data = yaml.safe_load(wf_path.read_text(encoding="utf-8"))
    assert data["permissions"] == {"contents": "read"}
    assert data["concurrency"]["cancel-in-progress"] is True
    assert "secrets." not in wf_path.read_text(encoding="utf-8")

    steps = data["jobs"]["verify"]["steps"]
    checkout = next(s for s in steps if str(s.get("uses", "")).startswith("actions/checkout@"))
    assert checkout["with"]["persist-credentials"] is False

    runs = "\n".join(str(s.get("run", "")) for s in steps)
    assert "--require-hashes" in runs
    assert "ruff check" in runs
    assert "compileall" in runs
    assert "pre-commit run --all-files" in runs
    assert "pytest -q" in runs
    assert "pip_audit" in runs
    assert "scripts/verify_all.py --sections 1,2,3,4,6,7" in runs
    assert "gitleaks-baseline.json" in runs

    docker_job = data["jobs"]["docker-smoke"]
    assert docker_job["permissions"] == {"contents": "read"}
    docker_runs = "\n".join(str(s.get("run", "")) for s in docker_job["steps"])
    assert "docker build" in docker_runs
    assert "DEMO_MODE=true" in docker_runs
    assert "/api/healthz" in docker_runs
    assert "docker push" not in docker_runs


def test_dependabot_config():
    dep_path = REPO_ROOT / ".github" / "dependabot.yml"
    data = yaml.safe_load(dep_path.read_text(encoding="utf-8"))
    assert data["version"] == 2
    ecos = {u["package-ecosystem"]: u["schedule"]["interval"] for u in data["updates"]}
    assert ecos == {"pip": "weekly", "github-actions": "weekly"}
