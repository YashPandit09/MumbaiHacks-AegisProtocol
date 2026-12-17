"""Lint test: fail if innerHTML/outerHTML/insertAdjacentHTML/document.write
interpolates untrusted data via `${}` template literals or string
concatenation with variables, unless the file:line is in the allowlist.

Allowed uses:
- Clearing containers: element.innerHTML = '' or ""
- Static markup only: element.innerHTML = '<p>static text</p>'
"""

from __future__ import annotations

from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
FRONTEND_DIR = REPO_ROOT / "frontend"

# Allowlist: file:line -> reason why safe
ALLOWLIST = {
    "dashboard.js:326": "clearing container (innerHTML = '')",
    "dashboard.js:336": "clearing container (innerHTML = '')",
    "dashboard.js:346": "clearing container (innerHTML = '')",
    "dashboard.js:394": "clearing container (innerHTML = '')",
    "dashboard.js:396": "static markup only (no data interpolation)",
    "scout-agent.html:128": "clearing container (innerHTML = '')",
    "scout-agent.html:177": "clearing container (innerHTML = '')",
    "scout-agent.html:193": "clearing container (innerHTML = '')",
}


def collect_dangerous_inner_html() -> list[str]:
    """Return list of 'file:line: reason' for dangerous innerHTML usages."""
    issues = []
    for f in sorted(FRONTEND_DIR.rglob("*.html")) + sorted(FRONTEND_DIR.rglob("*.js")):
        text = f.read_text(errors="ignore")
        for i, line in enumerate(text.splitlines(), start=1):
            # Match element.innerHTML = ... or element.outerHTML = ... or
            # element.insertAdjacentHTML(...)
            if not (
                "innerHTML" in line
                or "outerHTML" in line
                or "insertAdjacentHTML" in line
                or "document.write" in line
            ):
                continue

            key = f"{f.name}:{i}"
            if key in ALLOWLIST:
                continue

            # Dangerous if it contains `${` (template interpolation) or
            # string concatenation with a variable (+ varName)
            has_template = "${" in line
            has_concat = "+ " in line and any(
                v in line for v in ["item.", "data.", "claim.", "evidence.", "err.", "e.", "res."]
            )

            if has_template or has_concat:
                issues.append(f"{key}: interpolates untrusted data in innerHTML/outerHTML/write")
    return issues


def test_no_dangerous_inner_html():
    """Fail if any innerHTML/outerHTML/write interpolates untrusted data."""
    issues = collect_dangerous_inner_html()
    if issues:
        pytest.fail(
            "Dangerous innerHTML/outerHTML/write usages found (interpolates untrusted data):\n"
            + "\n".join(issues)
            + "\n\nFix by using textContent/createElement or escapeHtml() from /static/security.js.\n"
            "If a use is safe (static markup only or clearing a container), add it to ALLOWLIST "
            "in this test with a reason."
        )

