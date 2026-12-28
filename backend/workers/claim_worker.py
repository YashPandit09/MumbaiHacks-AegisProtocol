"""
Claim Worker

Asynchronous claim processing logic for the misinformation detection system.
This worker handles background processing of claims through the grounded
research and judge pipeline (`backend/services/claim_pipeline.py`).

All database access goes through `backend/db/database.py`.
A claim can never be stuck in "pending" forever: the whole pipeline is wrapped
in try/except/finally with a configurable timeout.
"""

from __future__ import annotations

import asyncio
import logging
import os

from backend.db.database import (
    get_claim_by_id,
    insert_evidence_bulk,
    update_claim_final_result,
    update_claim_status,
)
from backend.services.claim_pipeline import verify_claim_grounded
from backend.services.llm_client import LLMError

logger = logging.getLogger(__name__)

# Configurable timeout for the agent pipeline (seconds)
CLAIM_PROCESSING_TIMEOUT = int(os.getenv("CLAIM_PROCESSING_TIMEOUT", "90"))


def _safe_error_message(exc: Exception) -> str:
    """Return a concise, user-safe failure message for claim status."""
    if isinstance(exc, LLMError):
        return f"Verification failed ({exc.error_code}): {exc.message[:200]}"
    return f"Verification failed: {type(exc).__name__}"


async def process_claim(claim_id: str) -> None:
    """Process a claim asynchronously through the grounded verification pipeline."""
    logger.info("[ClaimWorker] [%s] Starting claim processing", claim_id)

    try:
        await asyncio.wait_for(
            _process_claim_pipeline(claim_id),
            timeout=CLAIM_PROCESSING_TIMEOUT,
        )
    except asyncio.TimeoutError:
        error_msg = f"Claim processing timed out after {CLAIM_PROCESSING_TIMEOUT} seconds"
        logger.error("[ClaimWorker] [%s] %s", claim_id, error_msg)
        try:
            update_claim_status(claim_id, "failed", error=error_msg)
        except Exception:
            logger.error("[ClaimWorker] [%s] Failed to record timeout error", claim_id)
    except Exception as e:
        error_msg = _safe_error_message(e)
        logger.error("[ClaimWorker] [%s] PROCESSING FAILED: %s", claim_id, e)
        try:
            update_claim_status(claim_id, "failed", error=error_msg)
        except Exception:
            logger.error("[ClaimWorker] [%s] Failed to record error status", claim_id)


async def _process_claim_pipeline(claim_id: str) -> None:
    """Inner pipeline logic — wrapped by timeout in `process_claim`."""
    claim = get_claim_by_id(claim_id)
    if not claim:
        logger.error("[ClaimWorker] [%s] Claim not found in database", claim_id)
        return

    claim_text = claim.get("normalized_text") or claim.get("claim_text") or ""
    update_claim_status(claim_id, "in_progress")

    result = await verify_claim_grounded(claim_text)

    evidence_items = [
        {
            "source_url": ev.get("source_url") or "",
            "domain": ev.get("domain") or "",
            "title": ev.get("title") or "",
            "summary": ev.get("summary") or "",
            "stance": ev.get("stance") or "neutral",
            "tier": ev.get("tier"),
        }
        for ev in result.get("evidence", [])
        if ev.get("summary") or ev.get("source_url")
    ]

    if evidence_items:
        insert_evidence_bulk(claim_id=claim_id, items=evidence_items)

    update_claim_final_result(
        claim_id=claim_id,
        verdict=result.get("verdict", "Unverified"),
        confidence=float(result.get("confidence", 0.5)),
        severity=result.get("severity", "Medium"),
        reasoning=result.get("explanation", ""),
        search_provider=result.get("search_provider"),
        grounded=result.get("grounded"),
        model_used=result.get("model_used"),
        fallback_used=result.get("fallback_used"),
    )

    logger.info(
        "[ClaimWorker] [%s] Completed verdict=%s grounded=%s provider=%s evidence_count=%d",
        claim_id,
        result.get("verdict"),
        result.get("grounded"),
        result.get("search_provider"),
        len(evidence_items),
    )
