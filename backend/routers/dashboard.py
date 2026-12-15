"""Dashboard API routes.

Endpoints (mounted under /api, no /api prefix here):
- GET /dashboard/claims
- GET /dashboard/debug
"""

import hashlib
import logging
import os
import uuid
from fastapi import APIRouter, HTTPException
from fastapi.responses import JSONResponse

from backend.services.dashboard_loader import (
    load_random_dashboard_claims,
    get_dashboard_claims_rotating,
)

logger = logging.getLogger(__name__)

router = APIRouter(tags=["dashboard"])


@router.get("/dashboard/claims")
async def get_dashboard_claims(fresh: bool = False):
    """Get dashboard claims (15 random claims with rotating cache)."""
    logger.info("[API] GET /dashboard/claims - Generating dashboard claims")
    try:
        if fresh:
            claims = load_random_dashboard_claims(n=15)
        else:
            logger.info("[API] Using rotating cache for dashboard claims")
            claims = get_dashboard_claims_rotating(
                n=15,
                ttl_seconds=int(os.getenv("DASHBOARD_TTL", "300")),
            )
        logger.info(f"[API] Loaded {len(claims)} dashboard claims")
        results = [
            {
                "claim": item.get("claim", ""),
                "verdict": item.get("label", "False"),
                "explanation": "Click 'Show Evidence' for AI-generated explanation.",
                "evidence_url": "",
            }
            for item in claims
        ]
        logger.info(f"[API] Returning {len(results)} dashboard claims")

        sample_id = str(uuid.uuid4())
        first_claim = results[0]["claim"] if results else ""
        checksum = hashlib.sha1(
            "\n".join([r["claim"] for r in results]).encode("utf-8", errors="ignore")
        ).hexdigest()

        safe_first_claim = first_claim[:80].encode('ascii', 'replace').decode('ascii')
        logger.info(f"[API] SampleId={sample_id} First='{safe_first_claim}' Checksum={checksum}")

        headers = {
            "Cache-Control": "no-store, no-cache, max-age=0, must-revalidate",
            "Pragma": "no-cache",
            "X-Dashboard-Source": "rotating",
            "X-Sample-Id": sample_id,
            "X-First-Claim": first_claim[:120].encode('ascii', 'replace').decode('ascii'),
            "X-Claims-Checksum": checksum,
        }
        return JSONResponse(content=results, headers=headers)
    except Exception as e:
        logger.error(f"[API] Error generating dashboard claims: {str(e)}")
        raise HTTPException(status_code=500, detail="Error generating dashboard claims")


@router.get("/dashboard/debug")
async def dashboard_debug():
    """Debug info for dashboard."""
    try:
        claims = get_dashboard_claims_rotating(
            n=15,
            ttl_seconds=int(os.getenv("DASHBOARD_TTL", "300")),
        )
        sample_id = str(uuid.uuid4())
        first_claim = claims[0]["claim"] if claims else ""
        checksum = hashlib.sha1(
            "\n".join([r["claim"] for r in claims]).encode("utf-8", errors="ignore")
        ).hexdigest()
        logger.info(
            f"[DEBUG] SampleId={sample_id} First='{first_claim[:80]}' "
            f"Checksum={checksum} size={len(claims)}"
        )
        return {
            "sample_id": sample_id,
            "first_claim": first_claim,
            "checksum": checksum,
            "count": len(claims),
            "claims_preview": claims[:3],
        }
    except Exception as e:
        logger.error(f"[DEBUG] dashboard_debug error: {e}")
        raise HTTPException(status_code=500, detail="Dashboard debug failed")
