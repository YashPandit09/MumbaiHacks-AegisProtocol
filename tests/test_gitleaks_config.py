"""Proof tests for `.gitleaks.toml` custom rules and scoped fake-value allowlist."""

from __future__ import annotations

import json
import os
import random
import shutil
import string
import subprocess
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
CONFIG_PATH = REPO_ROOT / ".gitleaks.toml"


def _find_gitleaks() -> str | None:
    on_path = shutil.which("gitleaks")
    if on_path:
        return on_path
    cache_root = Path(os.environ.get("USERPROFILE", str(Path.home()))) / ".cache" / "pre-commit"
    if cache_root.is_dir():
        for match in cache_root.rglob("gitleaks*"):
            if match.is_file() and match.name in ("gitleaks", "gitleaks.exe"):
                return str(match)
    return None


def _rand_token(rng: random.Random, alphabet: str, length: int) -> str:
    return "".join(rng.choices(alphabet, k=length))


def test_gitleaks_config_detects_realistic_keys_and_allows_fake_fixtures(tmp_path: Path):
    gl = _find_gitleaks()
    if not gl:
        pytest.skip("gitleaks binary not found on PATH or in pre-commit cache")

    rng = random.Random(20261228)
    alnum = string.ascii_letters + string.digits
    hexl = "0123456789abcdef"

    # Put files under tmp_path/tests/ to verify there is NO blanket path allowlist:
    # realistic keys MUST still trigger even inside tests/.
    tests_dir = tmp_path / "tests"
    tests_dir.mkdir()

    realistic_files = {
        "real_groq.txt": f"gsk_{_rand_token(rng, alnum, 52)}\n",
        "real_tavily.txt": f"tvly-{_rand_token(rng, alnum + '_-', 32)}\n",
        "real_apify.txt": f"apify_api_{_rand_token(rng, alnum, 36)}\n",
        "real_jwt.txt": (
            f"eyJ{_rand_token(rng, alnum + '_-', 28)}."
            f"eyJ{_rand_token(rng, alnum + '_-', 28)}."
            f"{_rand_token(rng, alnum + '_-', 24)}\n"
        ),
        "real_twilio_ac.txt": f"AC{_rand_token(rng, hexl, 32)}\n",
        "real_twilio_sk.txt": f"SK{_rand_token(rng, hexl, 32)}\n",
        "real_generic.txt": f"MY_CUSTOM_API_KEY={_rand_token(rng, alnum, 28)}\n",
    }
    for name, content in realistic_files.items():
        (tests_dir / name).write_text(content, encoding="utf-8")

    # Obviously fake fixtures under tests/ must be allowlisted (no findings).
    fake_file = tests_dir / "fake_fixtures.txt"
    fake_file.write_text(
        'GROQ_KEY="gsk_test_dummy_key_1234567890"\n'
        'LLM_API_KEY="canary-secret-value"\n'
        'TAVILY_API_KEY="tvly-placeholder-0000000000000000"\n'
        'API_TOKEN="aaaaaaaaaaaaaaaaaaaaaaaa"\n',
        encoding="utf-8",
    )

    proc = subprocess.run(
        [
            gl,
            "detect",
            "--no-git",
            "--source",
            str(tmp_path),
            "--config",
            str(CONFIG_PATH),
            "--redact=100",
            "--no-banner",
            "-f",
            "json",
            "-r",
            "-",
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    assert proc.returncode == 1, (
        f"Expected leaks found (exit 1), got {proc.returncode}: {proc.stderr}"
    )
    assert proc.stdout.strip().startswith("["), (
        f"Unexpected gitleaks output: {proc.stdout} {proc.stderr}"
    )
    findings = json.loads(proc.stdout)
    flagged_files = {Path(item["File"]).name for item in findings}
    flagged_rules = {item["RuleID"] for item in findings}

    for name in realistic_files:
        assert name in flagged_files, (
            f"Expected realistic key in {name} to be flagged; got {flagged_files}"
        )
    assert "fake_fixtures.txt" not in flagged_files, (
        f"Fake fixture file should not be flagged: {[f for f in findings if 'fake_fixtures' in f.get('File', '')]}"
    )
    assert {
        "groq-api-key",
        "tavily-api-key",
        "apify-api-token",
        "jwt-supabase-key",
        "twilio-account-sid",
        "twilio-api-key-sid",
        "generic-env-secret-assignment",
    }.issubset(flagged_rules), f"Missing expected rules in {flagged_rules}"


def test_gitleaks_baseline_suppresses_old_and_flags_new(tmp_path: Path):
    """A baselined finding is suppressed, while a newly committed realistic key still fails."""
    gl = _find_gitleaks()
    if not gl:
        pytest.skip("gitleaks binary not found on PATH or in pre-commit cache")

    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.email", "t@example.com"], check=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.name", "Test"], check=True)

    rng = random.Random(999)
    alnum = string.ascii_letters + string.digits
    (repo / "old.txt").write_text(f"gsk_{_rand_token(rng, alnum, 52)}\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(repo), "add", "old.txt"], check=True)
    subprocess.run(["git", "-C", str(repo), "commit", "-q", "-m", "old"], check=True)

    baseline = tmp_path / "baseline.json"
    gen = subprocess.run(
        [
            gl,
            "detect",
            "--source",
            str(repo),
            "--config",
            str(CONFIG_PATH),
            "--redact=100",
            "--no-banner",
            "--report-format",
            "json",
            "--report-path",
            str(baseline),
        ],
        capture_output=True,
        text=True,
    )
    assert gen.returncode == 1
    entries = json.loads(baseline.read_text(encoding="utf-8"))
    assert len(entries) == 1
    assert entries[0]["Secret"] == "REDACTED"

    clean = subprocess.run(
        [
            gl,
            "detect",
            "--source",
            str(repo),
            "--config",
            str(CONFIG_PATH),
            "--baseline-path",
            str(baseline),
            "--redact=100",
            "--no-banner",
        ],
        capture_output=True,
        text=True,
    )
    assert clean.returncode == 0, f"Expected baselined finding to pass: {clean.stderr}"

    (repo / "new.txt").write_text(f"gsk_{_rand_token(rng, alnum, 52)}\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(repo), "add", "new.txt"], check=True)
    subprocess.run(["git", "-C", str(repo), "commit", "-q", "-m", "new"], check=True)

    flagged = subprocess.run(
        [
            gl,
            "detect",
            "--source",
            str(repo),
            "--config",
            str(CONFIG_PATH),
            "--baseline-path",
            str(baseline),
            "--redact=100",
            "--no-banner",
            "-f",
            "json",
            "-r",
            "-",
        ],
        capture_output=True,
        text=True,
    )
    assert flagged.returncode == 1, f"Expected new key to fail: {flagged.stderr}"
    new_findings = json.loads(flagged.stdout)
    assert len(new_findings) == 1
    assert Path(new_findings[0]["File"]).name == "new.txt"
