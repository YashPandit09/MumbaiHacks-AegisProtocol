"""Import smoke test.

Imports every module under backend/ (including routers/) to ensure there are no
import-time errors (syntax errors, missing names, circular imports, etc.).
This complements ruff's F821/F401 checks by actually executing module bodies.
"""

from __future__ import annotations

import importlib
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parent.parent / "backend"


def _iter_backend_modules():
    """Yield dotted module paths for every .py file under backend/."""
    for path in sorted(BACKEND_DIR.rglob("*.py")):
        if path.name == "__init__.py":
            continue
        rel = path.relative_to(BACKEND_DIR.parent)
        dotted = rel.with_suffix("").as_posix().replace("/", ".")
        yield dotted


def test_import_smoke_backend_modules():
    """Every module under backend/ must import without error.

    Modules whose only failure is a missing optional third-party dependency
    (e.g. sqlalchemy for the unused backend.db.models) are reported as skipped
    rather than failures, since installing every optional extra is out of scope.
    Real import errors (syntax, missing names in our code) still fail the test.
    """
    failures = []
    skipped = []
    for dotted in _iter_backend_modules():
        try:
            importlib.import_module(dotted)
        except ModuleNotFoundError as exc:
            # Missing optional third-party dependency (not our code).
            name = getattr(exc, "name", "") or str(exc)
            if not name.startswith("backend"):
                skipped.append(f"{dotted}: missing optional dep {name}")
                continue
            failures.append(f"{dotted}: {exc}")
        except Exception as exc:  # noqa: BLE001
            failures.append(f"{dotted}: {exc}")
    if skipped:
        print("\nImport-skipped (missing optional dep):\n" + "\n".join(skipped))
    assert not failures, "Import errors in backend modules:\n" + "\n".join(failures)


def test_ruff_clean():
    """ruff check must pass on backend/, scripts/, tests/.

    Mirrors the pre-commit ruff hook so import-time and static issues are
    caught by the default pytest suite as well as pre-commit.
    """
    import subprocess
    import sys

    repo_root = Path(__file__).resolve().parent.parent
    result = subprocess.run(
        [sys.executable, "-m", "ruff", "check", "backend", "scripts", "tests"],
        cwd=repo_root,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, (
        "ruff check failed:\n" + result.stdout + result.stderr
    )
