"""War Room API routes.

Endpoints (mounted under /api, no /api prefix here):
- GET /war-room/signals
- GET /feed/live
- POST /deploy-response
"""

import logging
from typing import Dict
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from backend.auth import require_admin_if_configured
from backend.db import database as db
from backend.agents.scout_agent import ScoutAgent

logger = logging.getLogger(__name__)

router = APIRouter(tags=["war_room"])


class DeployResponseRequest(BaseModel):
    """Request body for deploying a crisis response."""

    event_id: int
    response_type: str  # 'cease_desist', 'official_denial', 'ceo_alert'


@router.get("/war-room/signals")
async def get_war_room_signals(limit: int = 20):
    """Get recent active signals detected by the Scout Agent."""
    logger.info(f"[API] GET /war-room/signals (limit={limit})")

    try:
        sb = db.get_supabase_client()
        if sb is None:
            logger.warning("[API] Supabase not configured, returning empty")
            return {"signals": [], "count": 0}
        response = (
            sb.table("active_signals")
            .select("*")
            .order("timestamp", desc=True)
            .limit(limit)
            .execute()
        )
        signals = response.data if response.data else []
        logger.info(f"[API] Returning {len(signals)} active signals")
        return {"signals": signals, "count": len(signals)}
    except Exception as e:
        logger.error(f"[API] Error fetching signals: {str(e)}")
        raise HTTPException(status_code=500, detail=f"Error fetching signals: {str(e)}")


@router.get("/feed/live")
async def get_live_feed(limit: int = 10):
    """Get recent verified threats (correlated misinformation + crashes)."""
    logger.info(f"[API] GET /feed/live (limit={limit})")

    try:
        sb = db.get_supabase_client()
        if sb is None:
            logger.warning("[API] Supabase not configured, returning empty")
            return {"threats": [], "count": 0}
        response = (
            sb.table("verified_threats")
            .select("*")
            .order("created_at", desc=True)
            .limit(limit)
            .execute()
        )
        threats = response.data if response.data else []
        logger.info(f"[API] Returning {len(threats)} verified threats")
        return {"threats": threats, "count": len(threats)}
    except Exception as e:
        logger.error(f"[API] Error fetching live feed: {str(e)}")
        raise HTTPException(status_code=500, detail=f"Error fetching live feed: {str(e)}")


@router.post("/deploy-response", dependencies=[Depends(require_admin_if_configured)])
async def deploy_response(request: DeployResponseRequest):
    """Deploy a crisis response for a verified threat."""
    logger.info(
        f"[API] POST /deploy-response - event_id={request.event_id}, type={request.response_type}"
    )

    try:
        sb = db.get_supabase_client()
        if sb is None:
            raise HTTPException(status_code=503, detail="Database not configured")

        # First, verify the event exists
        event_response = (
            sb.table("verified_threats").select("*").eq("id", request.event_id).execute()
        )

        if not event_response.data:
            logger.warning(f"[API] Event {request.event_id} not found")
            raise HTTPException(status_code=404, detail=f"Event {request.event_id} not found")

        event = event_response.data[0]
        ticker = event.get("ticker")

        # Get current stock price
        scout = ScoutAgent()
        stock_data = await scout.check_stock_impact(ticker)
        current_price = stock_data.get("current_price", 0.0)

        # Insert into deployed_measures
        measure_payload: Dict[str, object] = {
            "event_id": request.event_id,
            "measure_type": request.response_type,
            "current_stock_price": current_price,
            "stock_price_at_deployment": event.get("current_price"),
            "metadata": {
                "ticker": ticker,
                "deployed_via": "api",
            },
        }

        insert_response = sb.table("deployed_measures").insert(measure_payload).execute()

        # Mark response as deployed in verified_threats
        sb.table("verified_threats").update({"response_deployed": True}).eq(
            "id", request.event_id
        ).execute()

        logger.info(
            f"[API] Response deployed successfully: {request.response_type} "
            f"for event {request.event_id}"
        )

        return {
            "status": "success",
            "event_id": request.event_id,
            "response_type": request.response_type,
            "current_stock_price": current_price,
            "measure_id": insert_response.data[0]["id"] if insert_response.data else None,
        }

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"[API] Error deploying response: {str(e)}")
        raise HTTPException(status_code=500, detail=f"Error deploying response: {str(e)}")
