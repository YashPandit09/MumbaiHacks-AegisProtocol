"""Optional ADMIN_API_KEY authentication for mutating/expensive API routes.

Behavior:
  * If ADMIN_API_KEY is configured (non-placeholder): require a matching
    ``X-API-Key`` header or ``Authorization: Bearer <key>`` token (401 otherwise).
  * If ADMIN_API_KEY is unset and ENVIRONMENT == "production" (and DEMO_MODE
    is false): fail closed with HTTP 503.
  * In local development, tests, and DEMO_MODE without ADMIN_API_KEY: allow.
"""

import hmac

from fastapi import HTTPException, Request

from backend.config import get_settings


def _extract_api_key(request: Request) -> str:
    header_key = request.headers.get("X-API-Key")
    if header_key:
        return header_key.strip()
    auth = request.headers.get("Authorization", "")
    if auth.lower().startswith("bearer "):
        return auth[7:].strip()
    return ""


async def require_admin_if_configured(request: Request) -> None:
    """FastAPI dependency guarding mutating/costly API endpoints."""
    settings = get_settings()
    if settings.has_admin_key:
        expected = settings.ADMIN_API_KEY.get_secret_value()
        provided = _extract_api_key(request)
        if not provided or not hmac.compare_digest(provided, expected):
            raise HTTPException(
                status_code=401,
                detail={
                    "error": "Invalid or missing API key.",
                    "code": "unauthorized",
                },
            )
        return

    if settings.ENVIRONMENT == "production" and not settings.DEMO_MODE:
        raise HTTPException(
            status_code=503,
            detail={
                "error": "ADMIN_API_KEY must be configured in production.",
                "code": "admin_key_missing",
            },
        )
