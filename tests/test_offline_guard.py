"""Tests for scripts/offline_guard.py and offline verify_all sections."""

from __future__ import annotations

import re
import socket
import subprocess
import sys
from pathlib import Path

import pytest

from scripts import offline_guard

REPO_ROOT = Path(__file__).resolve().parent.parent


def test_offline_guard_blocks_external_host_and_logs_destination(tmp_path):
    """Negative test: subprocess with guard env is blocked and destination host is recorded."""
    log_path = tmp_path / "guard.log"
    env = offline_guard.guard_env(log_path=log_path)
    code = (
        "import socket\n"
        "try:\n"
        "    socket.create_connection(('example.invalid', 443), timeout=1)\n"
        "except RuntimeError as exc:\n"
        "    print(str(exc))\n"
        "    raise SystemExit(2)\n"
        "raise SystemExit(0)\n"
    )
    proc = subprocess.run(
        [sys.executable, "-c", code],
        cwd=str(REPO_ROOT),
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert proc.returncode == 2, proc.stdout + proc.stderr
    assert "example.invalid" in proc.stdout
    blocked = offline_guard.get_blocked_hosts(log_path)
    assert any("example.invalid" in entry for entry in blocked), blocked


def test_offline_guard_allows_loopback(tmp_path):
    """Loopback sockets remain usable under the offline guard with 0 blocked hosts."""
    log_path = tmp_path / "guard.log"
    env = offline_guard.guard_env(log_path=log_path)
    code = (
        "import socket\n"
        "with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as srv:\n"
        "    srv.bind(('127.0.0.1', 0))\n"
        "    srv.listen(1)\n"
        "    port = srv.getsockname()[1]\n"
        "    with socket.create_connection(('127.0.0.1', port), timeout=2):\n"
        "        pass\n"
    )
    proc = subprocess.run(
        [sys.executable, "-c", code],
        cwd=str(REPO_ROOT),
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert offline_guard.get_blocked_hosts(log_path) == []
    assert socket.getaddrinfo("127.0.0.1", 80)


@pytest.mark.slow
def test_verify_all_offline_sections_zero_outbound_connections():
    """Offline verify_all sections (1,3,4,6,7) record 0 outbound connection attempts."""
    # Section 2 is excluded here only to avoid recursive pytest invocation inside pytest.
    proc = subprocess.run(
        [sys.executable, "scripts/verify_all.py", "--sections", "1,3,4,6,7"],
        cwd=str(REPO_ROOT),
        capture_output=True,
        text=True,
        timeout=180,
    )
    assert proc.returncode == 0, proc.stdout[-1000:] + proc.stderr[-1000:]
    assert "0 outbound connection attempts blocked" in proc.stdout


def test_verify_all_fails_when_guard_records_external_host():
    """Negative test: a verify_all check attempting an external host fails with that host in the output."""
    code = (
        "import socket, sys\n"
        "from scripts import verify_all\n"
        "def _bad_section(live=False):\n"
        "    try:\n"
        "        socket.create_connection(('example.invalid', 443), timeout=1)\n"
        "    except Exception as exc:\n"
        "        verify_all.record('7', '7.9 probe', 'FAIL', f'Caught: {exc}')\n"
        "verify_all.SECTION_RUNNERS['7'] = _bad_section\n"
        "sys.argv = ['verify_all.py', '--sections', '7']\n"
        "raise SystemExit(verify_all.main())\n"
    )
    proc = subprocess.run(
        [sys.executable, "-c", code],
        cwd=str(REPO_ROOT),
        capture_output=True,
        text=True,
        timeout=30,
    )
    plain_out = re.sub(r"\x1b\[[0-9;]*m", "", proc.stdout)
    assert proc.returncode == 1, proc.stdout + proc.stderr
    assert "0.1 Offline network guard" in plain_out
    assert "example.invalid" in plain_out
    assert "[FAIL]" in plain_out
