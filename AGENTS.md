# AGENTS.md — AegisProtocol

Repository engineering rules and security invariants for contributors and coding agents.

## 1. Security Invariants
- **Secrets:** Never read, print, or commit secret values, `.env`, `*.log`, `eval/results/*`, or `.venv*`. Secret scanning runs via the `gitleaks` pre-commit hook (`.pre-commit-config.yaml` + `.gitleaks.toml`).
- **Prompt safety:** Untrusted claim text and retrieved snippets must pass through `backend/services/prompt_safety.py` delimiter escaping (`wrap_claim` / `sanitize_untrusted_text`).
- **Citations & confidence:** Attach real citation URLs, titles, and domains server-side only; drop unknown IDs and `low`-relevance rows; deduplicate canonical domains and enforce deterministic tier caps (`0.50–0.97`).
- **Auth & HTTP hardening:** Mutating `POST` routes enforce `require_admin_if_configured` (`backend/auth.py`, fail-closed `503` when `ENVIRONMENT=production` and non-demo). Enforce production CORS restrictions (no `*`), strict `TrustedHostMiddleware`, request size/type limits, rate limits, and defensive response headers/CSP.
- **Frontend:** Zero inline event handlers or inline `<script>` blocks, `textContent` rendering for untrusted data, and pinned SHA-384 SRI on external CDN scripts.
- **Database changes:** Database layer changes need tests and an explicit reason.

## 2. Dependencies
- Dependencies are hash-locked: edit `requirements.in` / `requirements-dev.in`, recompile `requirements.txt` / `requirements-dev.txt` with `pip-compile --generate-hashes` (add `--allow-unsafe` for `requirements-dev.txt`), and verify with `pip check` and `pip-audit`.

## 3. Testing & Verification
- Keep unit tests hermetic: network guard in `tests/conftest.py`, `FakeLLM`/`FakeSearch`, `Settings(_env_file=None)`, and patch `backend.db.database.get_settings` + clear `get_supabase_client` cache when testing API routes.
- Before every commit, run:
  1. `ruff check backend scripts tests`
  2. `python -m compileall -q backend scripts tests`
  3. Tests relevant to the change (full suite: `python -m pytest -q`)

## 4. Commit Discipline
- One logical change per commit with an imperative conventional prefix (`feat`/`fix`/`test`/`docs`/`chore`/`ci`/`refactor`).
- Check `git status --short` and `git diff --cached --stat` before committing; stage files explicitly (never `git add -A`).
- Never pass `--no-verify`; all pre-commit hooks must run.
- No `rebase`, `amend`, `reset --hard`, or history rewriting unless explicitly instructed.
- Keep `origin` push URL at `DISABLED_DO_NOT_PUSH` and commit locally only until explicitly asked to push to a specific `<remote> <branch>`.
