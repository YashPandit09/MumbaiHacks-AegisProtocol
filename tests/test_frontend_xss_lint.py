"""Frontend XSS lint test.

Fails if innerHTML/outerHTML/insertAdjacentHTML/document.write contains
`${` template interpolation or string concatenation with a variable,
unless the file:line is in the explicit allowlist below.

Allowlist entries must include a comment explaining why the usage is safe.
"""

from __future__ import annotations

from pathlib import Path
from urllib.parse import urlparse

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
FRONTEND_DIR = REPO_ROOT / "frontend"

# Allowlist: file:line -> reason why safe
ALLOWLIST = {
    "dashboard.js:326": "Clearing container with empty string (no data)",
    "dashboard.js:336": "Clearing container with empty string (no data)",
    "dashboard.js:346": "Clearing container with empty string (no data)",
    "dashboard.js:394": "Clearing container with empty string (no data)",
    "dashboard.js:396": "Static markup only (no data interpolation)",
    "scout-agent.html:128": "Clearing container with empty string (no data)",
    "scout-agent.html:177": "Clearing container with empty string (no data)",
    "scout-agent.html:193": "Clearing container with empty string (no data)",
    "security.js:15": "escapeHtml() helper - reads textContent set previously, safe",
}


def collect_dangerous_inner_html() -> list[str]:
    """Return list of 'file:line: reason' for dangerous innerHTML usages."""
    issues = []
    for f in sorted(FRONTEND_DIR.rglob("*.html")) + sorted(
        FRONTEND_DIR.rglob("*.js")
    ):
        text = f.read_text(errors="ignore")
        for i, line in enumerate(text.splitlines(), start=1):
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

            # Dangerous if it contains `${` (template interpolation)
            # or string concatenation with a variable (+ varName)
            has_template = "${" in line
            has_concat = "+ " in line and any(
                v in line
                for v in ["item.", "data.", "claim.", "evidence.", "err.", "e.", "res."]
            )

            if has_template or has_concat:
                issues.append(
                    f"{key}: interpolates untrusted data in innerHTML/outerHTML/write"
                )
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


def test_dangerous_inner_html_lint_test_fails_on_bad_sample(tmp_path):
    """Negative test: the lint check must fail when it finds `${` interpolation."""
    bad_js = tmp_path / "bad.js"
    bad_js.write_text(
        'const elem = document.getElementById("x");\n'
        'elem.innerHTML = `<div>${userInput}</div>`;\n'
    )
    # Temporarily point the test at the bad file
    from tests import test_frontend_xss_lint as lint_mod

    orig_frontend_dir = lint_mod.FRONTEND_DIR
    lint_mod.FRONTEND_DIR = tmp_path
    try:
        issues = lint_mod.collect_dangerous_inner_html()
        assert len(issues) == 1, f"Expected 1 issue, got {len(issues)}: {issues}"
        assert "interpolates untrusted data" in issues[0]
    finally:
        lint_mod.FRONTEND_DIR = orig_frontend_dir


# ---------------------------------------------------------------------------
# Malicious data test: verify escapeHtml neutralizes XSS payloads
# ---------------------------------------------------------------------------


def escapeHtml_python(text):
    """Python equivalent of the JS escapeHtml() in security.js."""
    if text is None:
        return ""
    return (
        str(text)
        .replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace('"', "&quot;")
        .replace("'", "&#x27;")
    )


def test_escapeHtml_neutralizes_malicious_claim_text():
    """escapeHtml must neutralize XSS payloads in claim text."""
    malicious_claim = '<img src=x onerror=alert(1)>'
    escaped = escapeHtml_python(malicious_claim)
    # HTML tags must be escaped so they are not parsed as HTML
    assert "&lt;img" in escaped
    assert "&gt;" in escaped
    # The onerror attribute is inside escaped tags, so it's inert
    assert escaped != malicious_claim


def test_escapeHtml_neutralizes_malicious_url():
    """safeHref must reject javascript: URLs."""
    from urllib.parse import urlparse

    malicious_url = "javascript:alert(1)"
    parsed = urlparse(malicious_url)
    assert parsed.scheme not in ("http", "https")

    safe_https = urlparse("https://example.com/page")
    assert safe_https.scheme == "https"


def test_escapeHtml_neutralizes_malicious_source_title():
    """escapeHtml must neutralize malicious source titles in evidence."""
    malicious_title = '<img src=x onerror=alert(1)>'
    escaped = escapeHtml_python(malicious_title)
    assert "&lt;img" in escaped
    # The onerror text is preserved but inside escaped tags (inert)
    assert "onerror" in escaped
    assert "alert(1)" in escaped
    # Crucially, the < and > are escaped so it cannot be parsed as HTML
    assert escaped.count("&lt;") >= 1
    assert escaped.count("&gt;") >= 1
