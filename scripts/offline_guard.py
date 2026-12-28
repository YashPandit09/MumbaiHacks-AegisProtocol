"""Non-loopback network guard for offline verification runs and subprocesses."""

from __future__ import annotations

import ipaddress
import os
import socket
from pathlib import Path
from typing import Dict, List, Optional

GUARD_ENV = "AEGIS_OFFLINE_GUARD"
GUARD_LOG_ENV = "AEGIS_OFFLINE_GUARD_LOG"

_LOOPBACK_NAMES = frozenset({"127.0.0.1", "::1", "localhost", "", "0.0.0.0"})
_OFFLINE_SITE_DIR = Path(__file__).resolve().parent / "offline_site"
_REPO_ROOT = Path(__file__).resolve().parent.parent

_INSTALLED = False
_BLOCKED_HOSTS: List[str] = []


def _normalize_host(raw: object) -> str:
    if raw is None:
        return ""
    if isinstance(raw, bytes):
        return raw.decode("utf-8", errors="replace").strip().lower()
    return str(raw).strip().lower()


def is_loopback_host(raw_host: object) -> bool:
    """Return True if raw_host refers strictly to loopback or unspecified local bind."""
    host = _normalize_host(raw_host)
    if host in _LOOPBACK_NAMES:
        return True
    try:
        ip = ipaddress.ip_address(host.strip("[]"))
        return ip.is_loopback
    except ValueError:
        return False


def _is_loopback_address(address: object) -> bool:
    if isinstance(address, tuple) and address:
        return is_loopback_host(address[0])
    return False


def _record_blocked(destination: str) -> None:
    _BLOCKED_HOSTS.append(destination)
    log_path = os.environ.get(GUARD_LOG_ENV)
    if log_path:
        try:
            with open(log_path, "a", encoding="utf-8") as fh:
                fh.write(f"{destination}\n")
        except OSError:
            pass


def _format_destination(address: object) -> str:
    if isinstance(address, tuple) and address:
        host = _normalize_host(address[0]) or "<empty>"
        if len(address) >= 2:
            return f"{host}:{address[1]}"
        return host
    return str(address)


def install_offline_guard(log_path: Optional[str | Path] = None) -> None:
    """Block all non-loopback TCP connections and DNS lookups in this process."""
    global _INSTALLED
    os.environ[GUARD_ENV] = "1"
    if log_path is not None:
        os.environ[GUARD_LOG_ENV] = str(log_path)
    if _INSTALLED:
        return

    orig_connect = socket.socket.connect
    orig_create_connection = socket.create_connection
    orig_getaddrinfo = socket.getaddrinfo

    def _guarded_connect(self, address):
        if getattr(self, "family", None) == getattr(socket, "AF_UNIX", -1) or _is_loopback_address(
            address
        ):
            return orig_connect(self, address)
        dest = _format_destination(address)
        _record_blocked(dest)
        raise RuntimeError(f"Offline guard blocked outbound network connection to {dest}")

    def _guarded_create_connection(address, *args, **kwargs):
        if _is_loopback_address(address):
            return orig_create_connection(address, *args, **kwargs)
        dest = _format_destination(address)
        _record_blocked(dest)
        raise RuntimeError(f"Offline guard blocked outbound network connection to {dest}")

    def _guarded_getaddrinfo(host, port, *args, **kwargs):
        if is_loopback_host(host):
            return orig_getaddrinfo(host, port, *args, **kwargs)
        dest = f"{_normalize_host(host)}:{port}" if port is not None else _normalize_host(host)
        _record_blocked(dest)
        raise RuntimeError(f"Offline guard blocked outbound DNS lookup for {dest}")

    socket.socket.connect = _guarded_connect  # type: ignore[method-assign]
    socket.create_connection = _guarded_create_connection  # type: ignore[assignment]
    socket.getaddrinfo = _guarded_getaddrinfo  # type: ignore[assignment]
    _INSTALLED = True


def get_blocked_hosts(log_path: Optional[str | Path] = None) -> List[str]:
    """Return blocked destinations recorded in-process and in the shared guard log."""
    seen: List[str] = list(_BLOCKED_HOSTS)
    path = Path(log_path) if log_path is not None else None
    if path is None and os.environ.get(GUARD_LOG_ENV):
        path = Path(os.environ[GUARD_LOG_ENV])
    if path is not None and path.exists():
        for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
            item = line.strip()
            if item and item not in seen:
                seen.append(item)
    return seen


def reset_blocked_hosts(log_path: Optional[str | Path] = None) -> None:
    """Clear recorded blocked hosts (used by tests)."""
    _BLOCKED_HOSTS.clear()
    path = Path(log_path) if log_path is not None else None
    if path is None and os.environ.get(GUARD_LOG_ENV):
        path = Path(os.environ[GUARD_LOG_ENV])
    if path is not None and path.exists():
        path.write_text("", encoding="utf-8")


def guard_env(
    base_env: Optional[Dict[str, str]] = None,
    log_path: Optional[str | Path] = None,
) -> Dict[str, str]:
    """Return an env dict enabling the offline guard via sitecustomize in subprocesses."""
    env = dict(os.environ if base_env is None else base_env)
    env[GUARD_ENV] = "1"
    if log_path is not None:
        env[GUARD_LOG_ENV] = str(log_path)
    elif GUARD_LOG_ENV in os.environ:
        env[GUARD_LOG_ENV] = os.environ[GUARD_LOG_ENV]

    existing_pp = env.get("PYTHONPATH", "")
    parts = [str(_OFFLINE_SITE_DIR), str(_REPO_ROOT)]
    if existing_pp:
        parts.extend(p for p in existing_pp.split(os.pathsep) if p and p not in parts)
    env["PYTHONPATH"] = os.pathsep.join(parts)
    env["NO_PROXY"] = "127.0.0.1,localhost"
    env["no_proxy"] = "127.0.0.1,localhost"
    return env
