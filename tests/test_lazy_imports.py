"""Tests verifying no backend module creates clients, agents, or reads settings on import."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent


def test_importing_all_backend_modules_creates_no_clients_or_settings_reads():
    """Fresh subprocess imports every backend/*.py module with constructor traps armed."""
    script = r"""
import importlib
import pathlib
import sys

root = pathlib.Path.cwd()
sys.path.insert(0, str(root))

counts = {"settings": 0, "apify": 0, "openai": 0, "supabase": 0, "twilio": 0, "ddgs": 0, "agents": 0}

import backend.config as cfg
orig_get_settings = cfg.get_settings
def trapped_get_settings():
    counts["settings"] += 1
    return orig_get_settings()
cfg.get_settings = trapped_get_settings

import apify_client
orig_apify = apify_client.ApifyClient
class TrappedApify:
    def __init__(self, *a, **kw):
        counts["apify"] += 1
        raise AssertionError("ApifyClient constructed at import time")
apify_client.ApifyClient = TrappedApify

import openai
class TrappedOpenAI:
    def __init__(self, *a, **kw):
        counts["openai"] += 1
        raise AssertionError("AsyncOpenAI constructed at import time")
openai.AsyncOpenAI = TrappedOpenAI

import supabase
class TrappedSupabase:
    def __call__(self, *a, **kw):
        counts["supabase"] += 1
        raise AssertionError("supabase.create_client called at import time")
supabase.create_client = TrappedSupabase()

try:
    import twilio.rest
    class TrappedTwilio:
        def __init__(self, *a, **kw):
            counts["twilio"] += 1
            raise AssertionError("twilio.rest.Client constructed at import time")
    twilio.rest.Client = TrappedTwilio
except ImportError:
    pass

try:
    import ddgs
    class TrappedDDGS:
        def __init__(self, *a, **kw):
            counts["ddgs"] += 1
            raise AssertionError("DDGS constructed at import time")
    ddgs.DDGS = TrappedDDGS
except ImportError:
    pass

modules = []
skipped = []
for py_file in sorted((root / "backend").rglob("*.py")):
    rel = py_file.relative_to(root).with_suffix("")
    parts = list(rel.parts)
    if parts[-1] == "__init__":
        parts = parts[:-1]
    mod_name = ".".join(parts)
    # backend.db.models is an unused legacy SQLAlchemy module (sqlalchemy not in requirements.txt)
    if mod_name == "backend.db.models":
        skipped.append(mod_name)
        continue
    modules.append(mod_name)
    importlib.import_module(mod_name)

# Also verify lazy factory functions exist and aren't module-level singletons
import backend.agents.personal_agent as pa
import backend.agents.coordinator_agent as ca
import backend.agents.scout_agent as sa
assert callable(pa.get_personal_watch_agent) and not hasattr(pa, "personal_watch_agent")
assert callable(ca.get_coordinator) and not hasattr(ca, "coordinator")
assert callable(sa.get_scout_agent) and not hasattr(sa, "scout_agent")

# Verify agent __init__ didn't run on import by checking lru_cache info
assert pa.get_personal_watch_agent.cache_info().currsize == 0
assert ca.get_coordinator.cache_info().currsize == 0
assert sa.get_scout_agent.cache_info().currsize == 0

assert all(v == 0 for v in counts.values()), f"Import-time side effects detected: {counts}"
print(f"IMPORTED_MODULES={len(modules)} SKIPPED={skipped} COUNTS={counts}")
"""
    proc = subprocess.run(
        [sys.executable, "-c", script],
        capture_output=True,
        text=True,
        cwd=REPO_ROOT,
        timeout=60,
    )
    assert proc.returncode == 0, f"STDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
    assert (
        "COUNTS={'settings': 0, 'apify': 0, 'openai': 0, 'supabase': 0, 'twilio': 0, 'ddgs': 0, 'agents': 0}"
        in proc.stdout
    )
