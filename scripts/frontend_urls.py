"""Shared frontend URL parsing and resolution for API contract checks.

Used by both ``tests/test_frontend_contract.py`` and ``scripts/verify_all.py`` so
that frontend ``fetch()`` calls are interpreted identically everywhere.

Resolves:
  * ``${API_BASE}``  → ``/api``
  * ``window.BACKEND_BASE`` → ``/api``
  * ``encodeURIComponent(...)`` → ``{param}``
  * remaining ``${...}`` template variables → ``{param}``
  * stray/malformed braces such as ``{param}}`` → ``{param}``
  * query strings are preserved
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
FRONTEND_DIR = REPO_ROOT / "frontend"


def resolve_url_template(template: str) -> str:
    """Resolve a frontend URL template to a concrete path string."""
    url = template.strip()
    url = re.sub(r"\$\{\s*API_BASE\s*\}", "/api", url)
    url = url.replace("window.BACKEND_BASE", "/api")
    url = re.sub(r"encodeURIComponent\([^)]+\)", "{param}", url)
    url = re.sub(r"\$\{[^}]+\}", "{param}", url)
    # Fix stray closing braces from malformed templates like {param}}
    url = re.sub(r"\}+", "}", url)
    url = re.sub(r"/{2,}", "/", url)
    return url


def extract_fetch_calls(text: str) -> list[dict[str, Any]]:
    """Extract fetch() calls from a string of JS/HTML text.

    Returns a list of dicts: {"method": str, "url": str, "body_keys": list[str]}.
    The ``url`` is fully resolved via :func:`resolve_url_template`.
    """
    calls: list[dict[str, Any]] = []
    for m in re.finditer(r"fetch\s*\(", text):
        start = m.end()
        depth = 1
        i = start
        while i < len(text) and depth > 0:
            if text[i] == "(":
                depth += 1
            elif text[i] == ")":
                depth -= 1
            i += 1
        if depth != 0:
            continue
        call_text = text[start : i - 1]

        url_match = re.match(
            r"\s*(?:`([^`]*)`|" + r'"([^"]*)"' + r"|'([^']*)')", call_text
        )
        if not url_match:
            continue
        url_template = url_match.group(1) or url_match.group(2) or url_match.group(3)
        url = resolve_url_template(url_template)
        if not url.startswith("/"):
            url = "/" + url

        rest = call_text[url_match.end() :].strip()
        method = "GET"
        body_keys: list[str] = []
        if rest.startswith(","):
            opts = rest[1:].strip()
            m_method = re.search(r"method\s*:\s*['\"]([^'\"]+)['\"]", opts)
            if m_method:
                method = m_method.group(1).upper()
            m_body = re.search(
                r'JSON\.stringify\(\s*\{([^}]*(?:\{[^}]*\}[^}]*)*)\}', opts
            )
            if m_body:
                body_keys = re.findall(
                    r"['\"]([^'\"]+)['\"]\s*:", m_body.group(1)
                )

        calls.append(
            {"method": method, "url": url, "body_keys": body_keys}
        )
    return calls


def collect_frontend_fetch_calls() -> list[dict[str, Any]]:
    """Scan frontend files and return fetch call dicts with file/line info."""
    calls: list[dict[str, Any]] = []
    for f in sorted(FRONTEND_DIR.rglob("*.html")) + sorted(
        FRONTEND_DIR.rglob("*.js")
    ):
        text = f.read_text(errors="ignore")
        for i, line in enumerate(text.splitlines(), start=1):
            if "fetch(" not in line:
                continue
            lines = text.splitlines()
            call_lines = []
            j = i - 1
            while j < len(lines):
                call_lines.append(lines[j])
                combined = "\n".join(call_lines)
                if combined.count("(") >= combined.count(")") and combined.count(
                    ")"
                ) > 0:
                    break
                j += 1
            combined = "\n".join(call_lines)
            for call in extract_fetch_calls(combined):
                calls.append(
                    {
                        "file": f.name,
                        "line": i,
                        "method": call["method"],
                        "url": call["url"],
                        "body_keys": call["body_keys"],
                    }
                )
    return calls
