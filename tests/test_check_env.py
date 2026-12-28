"""Tests for scripts/check_env.py strict default vs --offline mode."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

from scripts import check_env

REPO_ROOT = Path(__file__).resolve().parent.parent


def _clean_env(**overrides: str) -> dict[str, str]:
    env = {
        k: v
        for k, v in os.environ.items()
        if not k.startswith(("LLM_", "TAVILY_", "APIFY_", "TWILIO_", "SUPABASE_", "GEMINI_"))
        and k != "ADMIN_API_KEY"
    }
    env["DEMO_MODE"] = "false"
    env["ENVIRONMENT"] = "development"
    env.update(overrides)
    return env


def test_check_env_strict_exits_1_when_keys_missing(tmp_path):
    """Default mode (no flag) remains strict and exits 1 when LLM_API_KEY is missing."""
    proc = subprocess.run(
        [sys.executable, str(REPO_ROOT / "scripts" / "check_env.py")],
        cwd=tmp_path,
        env=_clean_env(),
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 1
    assert "required item(s) missing" in proc.stdout


def test_check_env_offline_exits_0_when_keys_missing(tmp_path):
    """--offline reports missing keys as INFO and exits 0 when Settings & .env.example are valid."""
    proc = subprocess.run(
        [sys.executable, str(REPO_ROOT / "scripts" / "check_env.py"), "--offline"],
        cwd=tmp_path,
        env=_clean_env(),
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "missing (INFO)" in proc.stdout
    assert "Offline check passed" in proc.stdout


def test_check_env_offline_exits_1_on_malformed_setting(tmp_path):
    """--offline exits 1 when a Settings value cannot be parsed."""
    proc = subprocess.run(
        [sys.executable, str(REPO_ROOT / "scripts" / "check_env.py"), "--offline"],
        cwd=tmp_path,
        env=_clean_env(LLM_MAX_RETRIES="not-an-integer"),
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 1
    assert "Settings failed to load" in proc.stdout


def test_check_env_offline_exits_1_on_undocumented_field(monkeypatch, tmp_path, capsys):
    """--offline exits 1 if .env.example is missing a Settings field."""
    env_example = tmp_path / ".env.example"
    env_example.write_text("LLM_BASE_URL=https://example.invalid\n", encoding="utf-8")
    orig_fn = check_env.find_undocumented_settings_fields
    monkeypatch.setattr(
        check_env,
        "find_undocumented_settings_fields",
        lambda: orig_fn(env_example),
    )
    monkeypatch.delenv("LLM_API_KEY", raising=False)
    monkeypatch.setenv("DEMO_MODE", "false")
    try:
        check_env.main(["--offline"])
    except SystemExit as exc:
        assert exc.code == 1
    else:
        raise AssertionError("Expected SystemExit(1)")
    out = capsys.readouterr().out
    assert "Undocumented Settings fields missing from .env.example" in out


def test_env_example_documents_all_settings_fields():
    assert check_env.find_undocumented_settings_fields() == []
