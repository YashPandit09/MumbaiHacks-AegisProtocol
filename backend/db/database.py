"""
Database Module

Supabase database operations for the misinformation detection system.
Handles all CRUD operations for claims and evidence tables.

The Supabase client is created lazily via get_supabase_client() so that
module import never depends on Supabase credentials being present. When
credentials are placeholders or missing, the in-memory path is used and
no network connection is attempted.
"""

import logging
from functools import lru_cache
from typing import Dict, Optional, List, Any
from supabase import create_client, Client
import uuid
from datetime import datetime, timezone

from backend.config import get_settings


# Configure logging
logging.basicConfig(
    level=logging.INFO,
    format="[%(asctime)s] %(levelname)s - %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
logger = logging.getLogger(__name__)

_mem_claims: Dict[str, Dict] = {}
_mem_hash_index: Dict[str, str] = {}
_mem_evidence: Dict[str, List[Dict]] = {}


@lru_cache()
def get_supabase_client() -> Optional[Client]:
    """Create and cache the Supabase client only when real credentials are present.

    Returns None when credentials are missing or placeholders — callers must
    fall back to the in-memory store. No network call is made unless the client
    is actually used for a query.
    """
    settings = get_settings()
    if not settings.has_supabase:
        logger.info("[Database] Supabase credentials not configured — using in-memory store")
        return None
    try:
        client = create_client(settings.SUPABASE_URL, settings.SUPABASE_SERVICE_ROLE_KEY)
        logger.info("[Database] Supabase client initialized successfully")
        return client
    except Exception as e:
        logger.error(f"[Database] Failed to initialize Supabase client: {str(e)}")
        return None


def _get_supabase() -> Optional[Client]:
    """Return the cached Supabase client (None if not configured)."""
    return get_supabase_client()


def insert_claim(claim_hash: str, claim_text: str, normalized_text: str) -> Dict:
    """
    Insert a new claim into the database.

    Args:
        claim_hash (str): SHA256 hash of the normalized claim text
        claim_text (str): Original claim text
        normalized_text (str): Normalized (lowercase, trimmed) claim text

    Returns:
        Dict: The inserted claim row

    Raises:
        Exception: If database operation fails
    """
    logger.info(f"[Database] Inserting claim with hash: {claim_hash}")
    logger.info(f"[Database] Claim text: {claim_text[:100]}...")

    if not _get_supabase():
        claim_id = str(uuid.uuid4())
        now = datetime.now(timezone.utc).isoformat()
        row = {
            "id": claim_id,
            "claim_hash": claim_hash,
            "claim_text": claim_text,
            "normalized_text": normalized_text,
            "status": "pending",
            "verdict": None,
            "confidence": None,
            "severity": None,
            "reasoning": None,
            "created_at": now,
            "updated_at": now,
        }
        _mem_claims[claim_id] = row
        _mem_hash_index[claim_hash] = claim_id
        logger.info(f"[Database] [Memory] Claim inserted successfully with ID: {claim_id}")
        return row
    try:
        data = {
            "claim_hash": claim_hash,
            "claim_text": claim_text,
            "normalized_text": normalized_text,
            "status": "pending",
            "verdict": None,
            "confidence": None,
            "severity": None,
            "reasoning": None,
        }
        sb = _get_supabase()
        if sb is None:
            raise RuntimeError("Supabase client not available")
        response = sb.table("claims").insert(data).execute()
        if not response.data:
            error_msg = "Failed to insert claim - no data returned"
            logger.error(f"[Database] {error_msg}")
            raise Exception(error_msg)
        claim_row = response.data[0]
        logger.info(f"[Database] Claim inserted successfully with ID: {claim_row.get('id')}")
        return claim_row
    except Exception as e:
        error_msg = f"Error inserting claim: {str(e)}"
        logger.error(f"[Database] {error_msg}")
        raise Exception(error_msg)


def get_claim_by_hash(claim_hash: str) -> Optional[Dict]:
    """
    Retrieve a claim by its hash.

    Args:
        claim_hash (str): SHA256 hash of the claim

    Returns:
        Optional[Dict]: Claim data or None if not found

    Raises:
        Exception: If database operation fails
    """
    logger.info(f"[Database] Retrieving claim by hash: {claim_hash}")

    if not _get_supabase():
        claim_id = _mem_hash_index.get(claim_hash)
        if claim_id and claim_id in _mem_claims:
            logger.info(f"[Database] [Memory] Claim found with hash: {claim_hash}")
            return _mem_claims[claim_id]
        logger.info(f"[Database] [Memory] No claim found with hash: {claim_hash}")
        return None
    try:
        sb = _get_supabase()
        if sb is None:
            raise RuntimeError("Supabase client not available")
        response = sb.table("claims").select("*").eq("claim_hash", claim_hash).execute()
        if response.data and len(response.data) > 0:
            logger.info(f"[Database] Claim found with hash: {claim_hash}")
            return response.data[0]
        else:
            logger.info(f"[Database] No claim found with hash: {claim_hash}")
            return None
    except Exception as e:
        error_msg = f"Error retrieving claim by hash: {str(e)}"
        logger.error(f"[Database] {error_msg}")
        raise Exception(error_msg)


def get_claim_by_id(claim_id: str) -> Optional[Dict]:
    """
    Retrieve a claim by its ID.

    Args:
        claim_id (str): Claim ID (UUID or integer)

    Returns:
        Optional[Dict]: Claim data or None if not found

    Raises:
        Exception: If database operation fails
    """
    logger.info(f"[Database] Retrieving claim by ID: {claim_id}")

    if not _get_supabase():
        row = _mem_claims.get(claim_id)
        if row:
            logger.info(f"[Database] [Memory] Claim found with ID: {claim_id}")
            return row
        logger.info(f"[Database] [Memory] No claim found with ID: {claim_id}")
        return None
    try:
        sb = _get_supabase()
        if sb is None:
            raise RuntimeError("Supabase client not available")
        response = sb.table("claims").select("*").eq("id", claim_id).execute()
        if response.data and len(response.data) > 0:
            logger.info(f"[Database] Claim found with ID: {claim_id}")
            return response.data[0]
        else:
            logger.info(f"[Database] No claim found with ID: {claim_id}")
            return None
    except Exception as e:
        error_msg = f"Error retrieving claim by ID: {str(e)}"
        logger.error(f"[Database] {error_msg}")
        raise Exception(error_msg)


def update_claim_status(claim_id: str, status: str, error: Optional[str] = None) -> Dict:
    """
    Update the status of a claim.

    Args:
        claim_id (str): Claim ID
        status (str): New status (pending, in_progress, completed, failed)
        error (Optional[str]): Safe, user-readable error message (no stack traces)

    Returns:
        Dict: Updated claim row

    Raises:
        Exception: If database operation fails
    """
    logger.info(f"[Database] Updating claim {claim_id} status to: {status}")

    if not _get_supabase():
        row = _mem_claims.get(claim_id)
        if not row:
            error_msg = f"Claim {claim_id} not found"
            logger.error(f"[Database] [Memory] {error_msg}")
            raise Exception(error_msg)
        row["status"] = status
        row["updated_at"] = datetime.now(timezone.utc).isoformat()
        if error is not None:
            row["error_message"] = error
        logger.info(f"[Database] [Memory] Claim {claim_id} status updated successfully")
        return row
    try:
        sb = _get_supabase()
        if sb is None:
            raise RuntimeError("Supabase client not available")
        update_data: Dict[str, object] = {"status": status}
        if error is not None:
            update_data["error_message"] = error
        response = sb.table("claims").update(update_data).eq("id", claim_id).execute()
        if not response.data:
            error_msg = f"Failed to update claim {claim_id} - no data returned"
            logger.error(f"[Database] {error_msg}")
            raise Exception(error_msg)
        logger.info(f"[Database] Claim {claim_id} status updated successfully")
        return response.data[0]
    except Exception as e:
        error_msg = f"Error updating claim status: {str(e)}"
        logger.error(f"[Database] {error_msg}")
        raise Exception(error_msg)


# One-time warning flags for missing optional schema columns in Supabase
_missing_evidence_cols_warned = False
_missing_claim_cols_warned = False


def _to_db_stance(stance: Optional[str]) -> str:
    """Translate canonical stance ('supporting'/'refuting'/'neutral') for DB schema."""
    s = (stance or "neutral").lower()
    if s in ("supporting", "support"):
        return "support"
    if s in ("refuting", "refute"):
        return "refute"
    return "neutral"


def _from_db_stance(stance: Optional[str]) -> str:
    """Translate DB stance ('support'/'refute'/'neutral') to canonical stance."""
    s = (stance or "neutral").lower()
    if s in ("support", "supporting"):
        return "supporting"
    if s in ("refute", "refuting"):
        return "refuting"
    return "neutral"


def update_claim_final_result(
    claim_id: str,
    verdict: str,
    confidence: float,
    severity: str,
    reasoning: str,
    search_provider: Optional[str] = None,
    grounded: Optional[bool] = None,
    model_used: Optional[str] = None,
    fallback_used: Optional[bool] = None,
) -> Dict:
    """
    Update a claim with final investigation results.

    Args:
        claim_id (str): Claim ID
        verdict (str): Final verdict (True, False, Misleading, Unverified)
        confidence (float): Confidence score (0.0 to 1.0)
        severity (str): Severity level (Low, Medium, High)
        reasoning (str): Explanation for the verdict
        search_provider (Optional[str]): Active search provider used for grounding
        grounded (Optional[bool]): Whether the verdict is grounded in retrieved sources

    Returns:
        Dict: Updated claim row

    Raises:
        Exception: If database operation fails
    """
    global _missing_claim_cols_warned
    logger.info(f"[Database] Updating claim {claim_id} with final results")
    logger.info(f"[Database] Verdict: {verdict}, Confidence: {confidence}, Severity: {severity}")

    if not _get_supabase():
        row = _mem_claims.get(claim_id)
        if not row:
            error_msg = f"Claim {claim_id} not found"
            logger.error(f"[Database] [Memory] {error_msg}")
            raise Exception(error_msg)
        row["verdict"] = verdict
        row["confidence"] = confidence
        row["severity"] = severity
        row["reasoning"] = reasoning
        if search_provider is not None:
            row["search_provider"] = search_provider
        if grounded is not None:
            row["grounded"] = grounded
        if model_used is not None:
            row["model_used"] = model_used
        if fallback_used is not None:
            row["fallback_used"] = bool(fallback_used)
        row["status"] = "completed"
        row["updated_at"] = datetime.now(timezone.utc).isoformat()
        logger.info(f"[Database] [Memory] Claim {claim_id} updated with final results successfully")
        return row
    sb = _get_supabase()
    if sb is None:
        raise RuntimeError("Supabase client not available")
    payload = {
        "verdict": verdict,
        "confidence": confidence,
        "severity": severity,
        "reasoning": reasoning,
        "status": "completed",
    }
    if search_provider is not None:
        payload["search_provider"] = search_provider
    if grounded is not None:
        payload["grounded"] = grounded
    if model_used is not None:
        payload["model_used"] = model_used
    if fallback_used is not None:
        payload["fallback_used"] = bool(fallback_used)
    try:
        try:
            response = sb.table("claims").update(payload).eq("id", claim_id).execute()
        except Exception as col_err:
            opt_keys = ("search_provider", "grounded", "model_used", "fallback_used")
            if any(k in payload for k in opt_keys) and (
                "column" in str(col_err).lower() or "schema" in str(col_err).lower()
            ):
                if not _missing_claim_cols_warned:
                    logger.warning(
                        f"[Database] claims optional columns missing ({col_err}) — storing without them"
                    )
                    _missing_claim_cols_warned = True
                for k in opt_keys:
                    payload.pop(k, None)
                response = sb.table("claims").update(payload).eq("id", claim_id).execute()
            else:
                raise
        if not response.data:
            error_msg = f"Failed to update claim {claim_id} with final results - no data returned"
            logger.error(f"[Database] {error_msg}")
            raise Exception(error_msg)
        logger.info(f"[Database] Claim {claim_id} updated with final results successfully")
        return response.data[0]
    except Exception as e:
        error_msg = f"Error updating claim final results: {str(e)}"
        logger.error(f"[Database] {error_msg}")
        raise Exception(error_msg)


def insert_evidence_bulk(
    claim_id: str,
    items: List[Dict[str, Any]],
) -> List[Dict]:
    """
    Insert multiple evidence items for a claim.

    Implemented on the current Supabase/in-memory layer so the next step
    (SQLAlchemy + Alembic migration) can swap the implementation without
    changing callers.

    Tolerates missing optional columns (domain, title, source_url) in Supabase:
    logs once and stores what the table supports.

    Args:
        claim_id: Claim ID this evidence is associated with
        items: List of dicts with keys: source_url, domain, title, summary, stance

    Returns:
        List[Dict]: The inserted evidence rows
    """
    global _missing_evidence_cols_warned
    logger.info(f"[Database] Inserting {len(items)} evidence items for claim: {claim_id}")

    if not _get_supabase():
        inserted: List[Dict] = []
        for item in items:
            ev = {
                "id": str(uuid.uuid4()),
                "claim_id": claim_id,
                "source_url": item.get("source_url") or "",
                "domain": item.get("domain") or "",
                "title": item.get("title") or "",
                "summary": item.get("summary", ""),
                "stance": _from_db_stance(item.get("stance")),
                "created_at": datetime.now(timezone.utc).isoformat(),
            }
            _mem_evidence.setdefault(claim_id, []).append(ev)
            inserted.append(ev)
        logger.info(
            f"[Database] [Memory] Inserted {len(inserted)} evidence items for claim {claim_id}"
        )
        return inserted

    sb = _get_supabase()
    if sb is None:
        raise RuntimeError("Supabase client not available")
    inserted: List[Dict] = []
    for item in items:
        stance_value = _to_db_stance(item.get("stance"))

        full_data = {
            "claim_id": claim_id,
            "source_url": item.get("source_url") or "",
            "domain": item.get("domain") or "",
            "title": item.get("title") or "",
            "summary": item.get("summary", ""),
            "stance": stance_value,
        }
        try:
            response = sb.table("evidence").insert(full_data).execute()
            if response.data:
                inserted.append(response.data[0])
        except Exception as e:
            if not _missing_evidence_cols_warned:
                logger.warning(
                    f"[Database] Evidence insert hit schema mismatch ({e}) — "
                    "falling back to core columns"
                )
                _missing_evidence_cols_warned = True
            # Fallback 1: core columns with source_url
            for fallback_data in (
                {
                    "claim_id": claim_id,
                    "source_url": item.get("source_url") or "",
                    "summary": item.get("summary", ""),
                    "stance": stance_value,
                },
                {
                    "claim_id": claim_id,
                    "summary": item.get("summary", ""),
                    "stance": stance_value,
                },
            ):
                try:
                    response = sb.table("evidence").insert(fallback_data).execute()
                    if response.data:
                        inserted.append(response.data[0])
                    break
                except Exception:
                    continue

    logger.info(
        f"[Database] Inserted {len(inserted)}/{len(items)} evidence items for claim {claim_id}"
    )
    return inserted


def insert_evidence(claim_id: str, source_url: Optional[str], summary: str, stance: str) -> Dict:
    """
    Insert evidence for a claim.

    Args:
        claim_id (str): Claim ID this evidence is associated with
        source_url (Optional[str]): URL of the evidence source
        summary (str): Summary of the evidence
        stance (str): Evidence stance (supporting, refuting, neutral)

    Returns:
        Dict: The inserted evidence row

    Raises:
        Exception: If database operation fails
    """
    logger.info(f"[Database] Inserting evidence for claim: {claim_id}")
    logger.info(f"[Database] Stance: {stance}, Source: {source_url or 'None'}")

    if not _get_supabase():
        ev = {
            "id": str(uuid.uuid4()),
            "claim_id": claim_id,
            "source_url": source_url,
            "summary": summary,
            "stance": stance,
            "created_at": datetime.now(timezone.utc).isoformat(),
        }
        _mem_evidence.setdefault(claim_id, []).append(ev)
        logger.info(f"[Database] [Memory] Evidence inserted successfully for claim {claim_id}")
        return ev
    sb = _get_supabase()
    if sb is None:
        raise RuntimeError("Supabase client not available")
    try:
        stance_value = stance
        if stance_value == "supporting":
            stance_value = "support"
        elif stance_value == "refuting":
            stance_value = "refute"
        elif stance_value not in ("support", "refute", "neutral"):
            stance_value = "neutral"
        data = {
            "claim_id": claim_id,
            "source_url": source_url or "",
            "summary": summary,
            "stance": stance_value,
        }
        response = sb.table("evidence").insert(data).execute()
        if not response.data:
            error_msg = "Failed to insert evidence - no data returned"
            logger.error(f"[Database] {error_msg}")
            raise Exception(error_msg)
        evidence_row = response.data[0]
        logger.info(f"[Database] Evidence inserted successfully with ID: {evidence_row.get('id')}")
        return evidence_row
    except Exception as e:
        error_msg = f"Error inserting evidence: {str(e)}"
        logger.error(f"[Database] {error_msg}")
        raise Exception(error_msg)


def get_evidence_by_claim_id(claim_id: str) -> List[Dict]:
    """
    Retrieve all evidence for a specific claim.

    Args:
        claim_id (str): Claim ID

    Returns:
        List[Dict]: List of evidence rows

    Raises:
        Exception: If database operation fails
    """
    logger.info(f"[Database] Retrieving evidence for claim: {claim_id}")

    if not _get_supabase():
        items = _mem_evidence.get(claim_id, [])
        logger.info(f"[Database] [Memory] Found {len(items)} evidence items for claim {claim_id}")
        return [{**item, "stance": _from_db_stance(item.get("stance"))} for item in items]
    sb = _get_supabase()
    if sb is None:
        raise RuntimeError("Supabase client not available")
    try:
        response = sb.table("evidence").select("*").eq("claim_id", claim_id).execute()
        rows = response.data or []
        logger.info(f"[Database] Found {len(rows)} evidence items for claim {claim_id}")
        return [{**row, "stance": _from_db_stance(row.get("stance"))} for row in rows]
    except Exception as e:
        error_msg = f"Error retrieving evidence: {str(e)}"
        logger.error(f"[Database] {error_msg}")
        raise Exception(error_msg)
