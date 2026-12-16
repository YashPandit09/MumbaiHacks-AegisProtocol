"""
Claim Worker

Asynchronous claim processing logic for the misinformation detection system.
This worker handles background processing of claims through the research and investigation pipeline.

The worker never touches the Supabase client directly — all database access goes
through functions in backend/db/database.py, which handle both Supabase and the
in-memory fallback.

A claim can never be stuck in "pending" forever: the whole pipeline is wrapped
in try/except/finally with a configurable timeout.
"""

import asyncio
import logging
import traceback
from typing import Optional

from backend.config import get_settings
from backend.agents.research_agent import ResearchAgent
from backend.agents.investigator_agent import InvestigatorAgent
from backend.db.database import (
    get_claim_by_id,
    update_claim_status,
    update_claim_final_result,
    insert_evidence_bulk,
)

settings = get_settings()

# Configure logging
logging.basicConfig(
    level=logging.INFO,
    format='[%(asctime)s] %(levelname)s - %(message)s',
    datefmt='%Y-%m-%d %H:%M:%S'
)
logger = logging.getLogger(__name__)

# Configurable timeout for the agent pipeline (seconds)
CLAIM_PROCESSING_TIMEOUT = int(
    __import__("os").getenv("CLAIM_PROCESSING_TIMEOUT", "90")
)


async def process_claim(claim_id: str):
    """
    Process a claim asynchronously through the research and investigation pipeline.

    This function:
    1. Fetches claim from database
    2. Sets claim status to "in_progress"
    3. Gathers evidence using ResearchAgent
    4. Determines verdict using InvestigatorAgent
    5. Inserts ONE evidence item (first refuting, else first supporting)
    6. Updates the database with final results
    7. Sets status to "completed" or "failed"

    The worker is wrapped in try/except/finally so a claim can never be stuck
    in "pending" forever. If the pipeline times out or fails, the claim is
    marked "failed" with a safe, user-readable error message.

    Args:
        claim_id (str): Unique identifier for the claim
    """
    logger.info(f"[ClaimWorker] [{claim_id}] Starting claim processing")

    try:
        # Run the pipeline with a configurable timeout
        await asyncio.wait_for(
            _process_claim_pipeline(claim_id),
            timeout=CLAIM_PROCESSING_TIMEOUT,
        )
    except asyncio.TimeoutError:
        error_msg = (
            f"Claim processing timed out after {CLAIM_PROCESSING_TIMEOUT} seconds"
        )
        logger.error(f"[ClaimWorker] [{claim_id}] {error_msg}")
        try:
            update_claim_status(claim_id, "failed", error=error_msg)
        except Exception:
            logger.error(f"[ClaimWorker] [{claim_id}] Failed to record timeout error")
    except Exception as e:
        error_msg = str(e)
        logger.error(f"[ClaimWorker] [{claim_id}] PROCESSING FAILED: {error_msg}")
        logger.error(f"[ClaimWorker] [{claim_id}] Full stack trace:")
        logger.error(traceback.format_exc())
        try:
            update_claim_status(claim_id, "failed", error=error_msg)
        except Exception:
            logger.error(f"[ClaimWorker] [{claim_id}] Failed to record error status")


async def _process_claim_pipeline(claim_id: str):
    """Inner pipeline logic — extracted so timeout can wrap it."""
    # Step 1: Fetch claim from database
    logger.info(f"[ClaimWorker] [{claim_id}] Fetching claim from database")
    claim = get_claim_by_id(claim_id)

    if not claim:
        logger.error(f"[ClaimWorker] [{claim_id}] Claim not found in database")
        return

    claim_text = claim.get("normalized_text") or claim.get("claim_text")
    logger.info(f"[ClaimWorker] [{claim_id}] Claim text: {claim_text[:100]}...")

    # Step 2: Update status to "in_progress"
    logger.info(f"[ClaimWorker] [{claim_id}] Updating status to 'in_progress'")
    update_claim_status(claim_id, "in_progress")

    # Step 3: Instantiate ResearchAgent
    logger.info(f"[ClaimWorker] [{claim_id}] Initializing ResearchAgent")
    research_agent = ResearchAgent()

    # Step 4: Gather evidence
    logger.info(f"[ClaimWorker] [{claim_id}] Running ResearchAgent.process()")
    evidence_json = research_agent.process(claim_text)

    logger.info(f"[ClaimWorker] [{claim_id}] Evidence gathering complete")
    logger.info(
        f"[ClaimWorker] [{claim_id}] Supporting evidence: "
        f"{len(evidence_json.get('supporting_evidence', []))} points"
    )
    logger.info(
        f"[ClaimWorker] [{claim_id}] Refuting evidence: "
        f"{len(evidence_json.get('refuting_evidence', []))} points"
    )

    # Step 5: Instantiate InvestigatorAgent
    logger.info(f"[ClaimWorker] [{claim_id}] Initializing InvestigatorAgent")
    investigator_agent = InvestigatorAgent()

    # Step 6: Determine verdict
    logger.info(f"[ClaimWorker] [{claim_id}] Running InvestigatorAgent.process()")
    verdict_json = investigator_agent.process(claim_text, evidence_json)

    logger.info(f"[ClaimWorker] [{claim_id}] Investigation complete")
    logger.info(f"[ClaimWorker] [{claim_id}] Verdict: {verdict_json.get('verdict')}")
    logger.info(f"[ClaimWorker] [{claim_id}] Confidence: {verdict_json.get('confidence')}")
    logger.info(f"[ClaimWorker] [{claim_id}] Severity: {verdict_json.get('severity')}")

    # Step 7: Reduce evidence to ONLY ONE
    # Pick first refuting evidence if available, else first supporting
    refuting_evidence = evidence_json.get("refuting_evidence", [])
    supporting_evidence = evidence_json.get("supporting_evidence", [])

    selected_evidence = None
    selected_stance = None

    if refuting_evidence and len(refuting_evidence) > 0:
        selected_evidence = refuting_evidence[0]
        selected_stance = "refuting"
        logger.info(f"[ClaimWorker] [{claim_id}] Selected refuting evidence")
    elif supporting_evidence and len(supporting_evidence) > 0:
        selected_evidence = supporting_evidence[0]
        selected_stance = "supporting"
        logger.info(f"[ClaimWorker] [{claim_id}] Selected supporting evidence")
    else:
        selected_evidence = "No evidence available"
        selected_stance = "neutral"
        logger.info(f"[ClaimWorker] [{claim_id}] No evidence available, using placeholder")

    # Step 8: Insert evidence items into database (bulk)
    logger.info(f"[ClaimWorker] [{claim_id}] Inserting evidence into database")
    evidence_items = []
    for ev in refuting_evidence[:1] + supporting_evidence[:1]:
        if ev:
            evidence_items.append({
                "source_url": None,  # No URLs in current phase
                "summary": ev,
                "stance": "refuting" if ev in refuting_evidence else "supporting",
            })
    insert_evidence_bulk(
        claim_id=claim_id,
        items=evidence_items,
    )

    # Step 9: Update claim with final results
    logger.info(f"[ClaimWorker] [{claim_id}] Updating claim with final results")
    update_claim_final_result(
        claim_id=claim_id,
        verdict=verdict_json.get("verdict"),
        confidence=verdict_json.get("confidence"),
        severity=verdict_json.get("severity"),
        reasoning=verdict_json.get("reasoning"),
    )

    logger.info(f"[ClaimWorker] [{claim_id}] Processing completed successfully")
    logger.info(
        f"[ClaimWorker] [{claim_id}] Final verdict: {verdict_json.get('verdict')} "
        f"(confidence: {verdict_json.get('confidence')}, severity: {verdict_json.get('severity')})"
    )
