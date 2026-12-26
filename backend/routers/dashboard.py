"""Dashboard API routes.

Endpoints (mounted under /api, no /api prefix here):
- GET /dashboard/claims
- GET /dashboard/debug
- POST /explain-claim
"""

import hashlib
import logging
import uuid
from typing import Dict
from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import JSONResponse

from backend.auth import require_admin_if_configured
from backend.config import get_settings
from backend.services.dashboard_loader import (
    load_random_dashboard_claims,
    get_dashboard_claims_rotating,
)
from backend.agents.research_agent import ResearchAgent
from backend.services.llm_client import LLMError

logger = logging.getLogger(__name__)

router = APIRouter(tags=["dashboard"])

_research_agent = None


def get_research_agent():
    """Lazy-load the ResearchAgent."""
    global _research_agent
    if _research_agent is None:
        logger.info("[FastAPI] Initializing ResearchAgent...")
        _research_agent = ResearchAgent()
    return _research_agent


@router.get("/dashboard/claims")
async def get_dashboard_claims(fresh: bool = False):
    """Get dashboard claims (15 random claims with rotating cache)."""
    logger.info("[API] GET /dashboard/claims - Generating dashboard claims")
    try:
        if fresh:
            claims = load_random_dashboard_claims(n=15)
        else:
            logger.info("[API] Using rotating cache for dashboard claims")
            settings = get_settings()
            claims = get_dashboard_claims_rotating(
                n=15,
                ttl_seconds=settings.DASHBOARD_TTL,
            )
        logger.info(f"[API] Loaded {len(claims)} dashboard claims")
        results = [
            {
                "claim": item.get("claim", ""),
                "verdict": item.get("label", "False"),
                "explanation": "Click 'Show Evidence' for AI-generated explanation.",
                "evidence_url": "",
                "source": "WELFake dataset (sample)",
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
        settings = get_settings()
        claims = get_dashboard_claims_rotating(
            n=15,
            ttl_seconds=settings.DASHBOARD_TTL,
        )
        sample_id = str(uuid.uuid4())
        first_claim = claims[0]["claim"] if claims else ""
        checksum = hashlib.sha1(
            "\n".join([r["claim"] for r in claims]).encode("utf-8", errors="ignore")
        ).hexdigest()
        logger.info(
            f"SampleId={sample_id} First='{first_claim[:80]}' "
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
        logger.error(f"dashboard_debug error: {e}")
        raise HTTPException(status_code=500, detail="Dashboard debug failed")


@router.post("/explain-claim", dependencies=[Depends(require_admin_if_configured)])
async def explain_claim(request: Dict):
    """Generate AI explanation for a claim (used by dashboard 'Show Evidence')."""
    claim_text = request.get("claim", "")
    verdict = request.get("verdict", "False")
    logger.info(f"[API] POST /explain-claim - Claim: {claim_text[:50]} (verdict={verdict})")
    try:
        agent = get_research_agent()
        result = await agent.generate_dashboard_explanation(claim_text, verdict)
        payload = {
            "explanation": result.get("explanation", "Explanation unavailable."),
            "evidence_url": result.get("evidence_url", ""),
            "evidence": result.get("evidence", []),
            "grounded": bool(result.get("grounded", False)),
            "sources_count": int(result.get("sources_count", 0)),
        }
        if result.get("demo"):
            payload["demo"] = True
        return payload
    except LLMError:
        raise
    except Exception as e:
        logger.error(f"[API] Error generating explanation: {str(e)}")
        return {
            "explanation": "Unable to generate explanation right now.",
            "evidence_url": "",
            "evidence": [],
            "grounded": False,
            "sources_count": 0,
        }
