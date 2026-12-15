"""Health API routes.

Endpoints (mounted under /api, no /api prefix here):
- GET /healthz
"""

import logging
from fastapi import APIRouter

logger = logging.getLogger(__name__)

router = APIRouter(tags=["health"])


@router.get("/healthz")
async def healthz():
    """Health check endpoint."""
    return {"status": "ok"}
