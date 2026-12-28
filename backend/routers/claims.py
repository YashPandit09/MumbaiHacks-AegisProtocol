"""Claims API routes.

Endpoints (mounted under /api, no /api prefix here):
- POST /claims/submit
- GET /claims/{claim_id}
- GET /claims
"""

import logging
from typing import Optional
from fastapi import APIRouter, BackgroundTasks, HTTPException
from pydantic import BaseModel

from backend.config import get_settings
from backend.log_redaction import truncate_for_log
from backend.agents.claim_ingestion_agent import ClaimIngestionAgent
from backend.db import database as db
from backend.workers.claim_worker import process_claim

logger = logging.getLogger(__name__)

router = APIRouter(tags=["claims"])


class ClaimSubmitRequest(BaseModel):
    """Request model for submitting a claim."""

    claim_text: str
    source_url: Optional[str] = None


class ClaimSubmitResponse(BaseModel):
    """Response model for claim submission."""

    claim_id: str
    status: str
    is_new: bool
    demo: Optional[bool] = None


# Lazy-loaded agent instances
_claim_ingestion_agent = None


def get_claim_ingestion_agent():
    """Lazy-load the ClaimIngestionAgent."""
    global _claim_ingestion_agent
    if _claim_ingestion_agent is None:
        logger.info("[FastAPI] Initializing ClaimIngestionAgent...")
        _claim_ingestion_agent = ClaimIngestionAgent()
    return _claim_ingestion_agent


@router.post(
    "/claims/submit",
    response_model=ClaimSubmitResponse,
)
async def submit_claim(request: ClaimSubmitRequest, background_tasks: BackgroundTasks):
    """Submit a claim for fact-checking.

    This endpoint:
    1. Ingests the claim using ClaimIngestionAgent
    2. Checks if claim already exists by hash
    3. If existing, returns existing claim
    4. If new, inserts into database and triggers background processing
    5. Returns claim_id and status immediately
    """
    logger.info("[API] POST /claims/submit - Claim: %s", truncate_for_log(request.claim_text))

    # Enforce MAX_CLAIM_CHARS -> 422
    settings = get_settings()
    max_chars = settings.MAX_CLAIM_CHARS
    if len(request.claim_text or "") > max_chars:
        logger.warning(
            "[API] Claim exceeds MAX_CLAIM_CHARS (%d): %s",
            max_chars,
            truncate_for_log(request.claim_text),
        )
        raise HTTPException(
            status_code=422,
            detail={
                "error": f"Claim exceeds maximum length of {max_chars} characters.",
                "code": "claim_too_long",
            },
        )

    # Fail safely if LLM is not configured and we are not in demo mode
    settings = get_settings()
    if not settings.has_llm and not settings.DEMO_MODE:
        raise HTTPException(
            status_code=503,
            detail={
                "error": "LLM API is not configured. Set LLM_API_KEY or enable DEMO_MODE.",
                "code": "llm_not_configured",
            },
        )

    try:
        claim_ingestion_agent = get_claim_ingestion_agent()
        ingest_result = claim_ingestion_agent.ingest(
            claim_text=request.claim_text,
            source_url=request.source_url,
        )

        claim_hash = ingest_result["claim_id"]  # This is the SHA256 hash
        normalized_text = ingest_result["normalized_text"]

        logger.info(f"[API] Claim hash: {claim_hash}")

        # Check if claim already exists
        existing_claim = db.get_claim_by_hash(claim_hash)

        if existing_claim:
            logger.info(f"[API] Claim already exists with ID: {existing_claim['id']}")
            return ClaimSubmitResponse(
                claim_id=str(existing_claim["id"]),
                status=existing_claim["status"],
                is_new=False,
            )

        # Insert new claim into database
        logger.info("[API] Inserting new claim into database...")
        inserted_claim = db.insert_claim(
            claim_hash=claim_hash,
            claim_text=request.claim_text,
            normalized_text=normalized_text,
        )

        claim_id = str(inserted_claim["id"])
        logger.info(f"[API] New claim inserted with ID: {claim_id}")

        # Trigger background processing
        background_tasks.add_task(process_claim, claim_id)
        logger.info(f"[API] Background processing task added for claim_id: {claim_id}")

        return ClaimSubmitResponse(
            claim_id=claim_id,
            status="pending",
            is_new=True,
            demo=True if (get_settings().DEMO_MODE and not get_settings().has_llm) else None,
        )

    except Exception as e:
        logger.error(f"[API] Error submitting claim: {str(e)}")
        raise HTTPException(status_code=500, detail=f"Error processing claim: {str(e)}")


@router.get("/claims/{claim_id}")
async def get_claim_status(claim_id: str):
    """Get the status and results of a claim."""
    logger.info(f"[API] GET /claims/{claim_id}")

    try:
        claim = db.get_claim_by_id(claim_id)

        if not claim:
            logger.warning(f"[API] Claim not found: {claim_id}")
            raise HTTPException(status_code=404, detail=f"Claim not found: {claim_id}")

        logger.info(f"[API] Claim found with status: {claim['status']}")

        evidence_list = db.get_evidence_by_claim_id(claim_id)
        logger.info(f"[API] Found {len(evidence_list)} evidence items for claim {claim_id}")

        response = {
            "claim_id": claim_id,
            "claim_hash": claim.get("claim_hash"),
            "claim_text": claim.get("claim_text"),
            "normalized_text": claim.get("normalized_text"),
            "status": claim.get("status"),
            "verdict": claim.get("verdict"),
            "confidence": claim.get("confidence"),
            "severity": claim.get("severity"),
            "explanation": claim.get("reasoning"),
            "grounded": bool(claim.get("grounded", False)),
            "search_provider": claim.get("search_provider"),
            "model_used": claim.get("model_used"),
            "fallback_used": bool(claim.get("fallback_used", False)),
            "error_message": claim.get("error_message"),
            "evidence": evidence_list,
            "created_at": claim.get("created_at"),
            "updated_at": claim.get("updated_at"),
        }

        logger.info(f"[API] Returning claim data for {claim_id}")
        return response

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"[API] Error retrieving claim: {str(e)}")
        raise HTTPException(status_code=500, detail=f"Error retrieving claim: {str(e)}")


@router.get("/claims")
async def list_all_claims(limit: int = 50, offset: int = 0):
    """List all claims in the system (for debugging/testing)."""
    logger.info(f"[API] GET /claims - Listing claims (limit={limit}, offset={offset})")

    try:
        sb = db.get_supabase_client()
        if sb is None:
            logger.warning("[API] Supabase not configured, returning empty list")
            return {"total_claims": 0, "limit": limit, "offset": offset, "claims": []}
        response = (
            sb.table("claims")
            .select("id, claim_text, status, verdict, created_at")
            .range(offset, offset + limit - 1)
            .execute()
        )

        claims_list = response.data if response.data else []

        logger.info(f"[API] Returning {len(claims_list)} claims")

        return {
            "total_claims": len(claims_list),
            "limit": limit,
            "offset": offset,
            "claims": claims_list,
        }

    except Exception as e:
        logger.error(f"[API] Error listing claims: {str(e)}")
        raise HTTPException(status_code=500, detail=f"Error listing claims: {str(e)}")
