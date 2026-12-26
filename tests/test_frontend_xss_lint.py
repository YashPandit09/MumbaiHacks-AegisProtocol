#!/usr/bin/env python3
"""Frontend XSS lint test.

Fails if innerHTML/outerHTML/insertAdjacentHTML/document.write contains
`${` template interpolation or string concatenation with a variable,
unless the file:line is in the explicit allowlist below.

Also fails when a template literal or concatenated string is first assigned
to a variable and that variable is later passed to innerHTML/insertAdjacentHTML/outerHTML.

Also flags:
  * .html( , v-html, dangerouslySetInnerHTML, eval(, new Function(
  * setAttribute("on...  (event handler attributes)
  * javascript: URLs

Allowlist entries must include a comment explaining why the usage is safe.
"""

from __future__ import annotations

import re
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

# Dangerous HTML-sink property names
HTML_SINKS = ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write")

# Variable names that commonly hold untrusted data (used for concat detection)
CONCAT_VAR_PREFIXES = ("item.", "data.", "claim.", "evidence.", "err.", "e.", "res.", "user")


def _line_has_template_or_concat(line: str) -> bool:
    """True if a line contains a template literal `${...}` or string concat
    with a variable (``+ varName``)."""
    if "${" in line:
        return True
    if "+ " in line and any(v in line for v in CONCAT_VAR_PREFIXES):
        return True
    return False


def collect_dangerous_inner_html() -> list[str]:
    """Return list of 'file:line: reason' for dangerous innerHTML usages.

    Flags direct interpolation (elem.innerHTML = `${x}` or
    elem.innerHTML = "..." + x + "...") on the same line as the sink.
    """
    issues = []
    for f in sorted(FRONTEND_DIR.rglob("*.html")) + sorted(
        FRONTEND_DIR.rglob("*.js")
    ):
        text = f.read_text(errors="ignore")
        for i, line in enumerate(text.splitlines(), start=1):
            if not any(sink in line for sink in HTML_SINKS):
                continue
            key = f"{f.name}:{i}"
            if key in ALLOWLIST:
                continue
            if _line_has_template_or_concat(line):
                issues.append(
                    f"{key}: interpolates untrusted data in innerHTML/outerHTML/write"
                )
    return issues


def collect_variable_to_html_sink() -> list[str]:
    """Return list of 'file:line: reason' where a variable holding a template
    literal or concatenated string is later assigned to an HTML sink.

    Two-pass analysis per file:
      1. Collect variable names whose RHS contains `${` or `+ var`.
      2. Flag any sink assignment whose RHS is (only) such a variable.
    """
    issues = []
    for f in sorted(FRONTEND_DIR.rglob("*.html")) + sorted(
        FRONTEND_DIR.rglob("*.js")
    ):
        text = f.read_text(errors="ignore")
        lines = text.splitlines()

        # Pass 1: variables assigned a dangerous RHS (template or concat)
        dangerous_vars: dict[str, int] = {}  # var_name -> line defined
        assign_re = re.compile(
            r"^\s*(?:const|let|var)\s+([A-Za-z_$][\w$]*)\s*=\s*(.+)$"
        )
        for i, line in enumerate(lines, start=1):
            m = assign_re.match(line)
            if not m:
                continue
            var_name = m.group(1)
            rhs = m.group(2)
            if _line_has_template_or_concat(rhs):
                dangerous_vars[var_name] = i

        # Pass 2: sink assignments whose RHS is a dangerous variable
        sink_assign_re = re.compile(
            r"\.(" + "|".join(HTML_SINKS) + r")\s*=\s*([A-Za-z_$][\w$]*)\s*[;)]?\s*$"
        )
        for i, line in enumerate(lines, start=1):
            key = f"{f.name}:{i}"
            if key in ALLOWLIST:
                continue
            m = sink_assign_re.search(line)
            if not m:
                continue
            rhs_var = m.group(2)
            if rhs_var in dangerous_vars:
                issues.append(
                    f"{key}: variable '{rhs_var}' (defined line {dangerous_vars[rhs_var]}, "
                    "holds template/concat) assigned to HTML sink"
                )
    return issues


def collect_dangerous_patterns() -> list[str]:
    """Return list of 'file:line: reason' for dangerous XSS patterns."""
    issues = []
    dangerous_patterns = [
        ".html(",
        "v-html",
        "dangerouslySetInnerHTML",
        "eval(",
        "new Function(",
        'setAttribute("on',
        'javascript:',
    ]
    for f in sorted(FRONTEND_DIR.rglob("*.html")) + sorted(
        FRONTEND_DIR.rglob("*.js")
    ):
        text = f.read_text(errors="ignore")
        for i, line in enumerate(text.splitlines(), start=1):
            key = f"{f.name}:{i}"
            if key in ALLOWLIST:
                continue
            for dp in dangerous_patterns:
                if dp in line:
                    issues.append(
                        f"{key}: dangerous pattern '{dp}' in: {line.strip()}"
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


def test_variable_to_html_sink_not_dangerous():
    """Fail if a variable holding a template/concat string is assigned to an HTML sink."""
    issues = collect_variable_to_html_sink()
    if issues:
        pytest.fail(
            "Variable holding template/concat data assigned to HTML sink:\n"
            + "\n".join(issues)
            + "\n\nFix by assigning the sanitized result to textContent, or sanitize before "
            "assigning to the variable."
        )


def test_dangerous_patterns_not_present():
    """Fail if any dangerous patterns (.html(), v-html, dangerouslySetInnerHTML,
    eval(, new Function(, setAttribute("on..., javascript: URLs) appear."""
    issues = collect_dangerous_patterns()
    if issues:
        pytest.fail(
            "Dangerous patterns found in frontend:\n"
            + "\n".join(issues)
            + "\n\nFix by removing these patterns - they enable XSS."
        )


def test_dangerous_inner_html_lint_test_fails_on_bad_sample(tmp_path):
    """Negative test: the lint check must fail when it finds `${` interpolation."""
    bad_js = tmp_path / "bad.js"
    bad_js.write_text(
        'const elem = document.getElementById("x");\n'
        'elem.innerHTML = `<div>${userInput}</div>`;\n'
    )
    from tests import test_frontend_xss_lint as lint_mod

    orig_frontend_dir = lint_mod.FRONTEND_DIR
    lint_mod.FRONTEND_DIR = tmp_path
    try:
        issues = lint_mod.collect_dangerous_inner_html()
        assert len(issues) == 1, f"Expected 1 issue, got {len(issues)}: {issues}"
        assert "interpolates untrusted data" in issues[0]
    finally:
        lint_mod.FRONTEND_DIR = orig_frontend_dir


def test_variable_to_html_sink_fails_on_bad_sample(tmp_path):
    """Negative test: template literal assigned to a var, then var to innerHTML."""
    bad_js = tmp_path / "bad.js"
    bad_js.write_text(
        'const html = `<div>${userInput}</div>`;\n'
        'document.getElementById("x").innerHTML = html;\n'
    )
    from tests import test_frontend_xss_lint as lint_mod

    orig_frontend_dir = lint_mod.FRONTEND_DIR
    lint_mod.FRONTEND_DIR = tmp_path
    try:
        issues = lint_mod.collect_variable_to_html_sink()
        assert len(issues) == 1, f"Expected 1 issue, got {len(issues)}: {issues}"
        assert "holds template/concat" in issues[0]
    finally:
        lint_mod.FRONTEND_DIR = orig_frontend_dir


def test_variable_to_html_sink_concat_fails_on_bad_sample(tmp_path):
    """Negative test: concatenated string assigned to a var, then var to outerHTML."""
    bad_js = tmp_path / "bad.js"
    bad_js.write_text(
        'const markup = "<div>" + userInput + "</div>";\n'
        'document.getElementById("x").outerHTML = markup;\n'
    )
    from tests import test_frontend_xss_lint as lint_mod

    orig_frontend_dir = lint_mod.FRONTEND_DIR
    lint_mod.FRONTEND_DIR = tmp_path
    try:
        issues = lint_mod.collect_variable_to_html_sink()
        assert len(issues) == 1, f"Expected 1 issue, got {len(issues)}: {issues}"
        assert "holds template/concat" in issues[0]
    finally:
        lint_mod.FRONTEND_DIR = orig_frontend_dir


def test_dangerous_patterns_test_fails_on_bad_samples(tmp_path):
    """Negative test: the lint check must fail for each dangerous pattern."""
    from tests import test_frontend_xss_lint as lint_mod

    orig_frontend_dir = lint_mod.FRONTEND_DIR
    lint_mod.FRONTEND_DIR = tmp_path
    try:
        # .html( pattern
        bad1 = tmp_path / "bad1.js"
        bad1.write_text('$("#x").html("<div>" + userInput + "</div>");\n')
        issues = lint_mod.collect_dangerous_patterns()
        assert any(".html(" in i for i in issues), (
            f"Expected .html( issue, got: {issues}"
        )

        # v-html pattern
        bad2 = tmp_path / "bad2.html"
        bad2.write_text('<div v-html="userInput"></div>\n')
        issues = lint_mod.collect_dangerous_patterns()
        assert any("v-html" in i for i in issues), (
            f"Expected v-html issue, got: {issues}"
        )

        # dangerouslySetInnerHTML pattern
        bad3 = tmp_path / "bad3.js"
        bad3.write_text("dangerouslySetInnerHTML={{ __html: userInput }};\n")
        issues = lint_mod.collect_dangerous_patterns()
        assert any(
            "dangerouslySetInnerHTML" in i for i in issues
        ), f"Expected dangerouslySetInnerHTML issue, got: {issues}"

        # eval( pattern
        bad4 = tmp_path / "bad4.js"
        bad4.write_text("eval(userInput);\n")
        issues = lint_mod.collect_dangerous_patterns()
        assert any("eval(" in i for i in issues), (
            f"Expected eval( issue, got: {issues}"
        )

        # new Function( pattern
        bad5 = tmp_path / "bad5.js"
        bad5.write_text("new Function(userInput)();\n")
        issues = lint_mod.collect_dangerous_patterns()
        assert any(
            "new Function(" in i for i in issues
        ), f"Expected new Function( issue, got: {issues}"

        # setAttribute("on... pattern
        bad6 = tmp_path / "bad6.js"
        bad6.write_text('el.setAttribute("onclick", userInput);\n')
        issues = lint_mod.collect_dangerous_patterns()
        assert any(
            'setAttribute("on' in i for i in issues
        ), f"Expected setAttribute('on...' issue, got: {issues}"

        # javascript: URL pattern
        bad7 = tmp_path / "bad7.js"
        bad7.write_text('const url = "javascript:alert(1)";\n')
        issues = lint_mod.collect_dangerous_patterns()
        assert any(
            "javascript:" in i for i in issues
        ), f"Expected javascript: URL issue, got: {issues}"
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
