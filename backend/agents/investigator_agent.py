"""
Investigator Agent

Provides structured claim verdict evaluation using `llm_client` and Pydantic schemas.
"""

from __future__ import annotations

import json
import logging
from typing import Dict, Literal

from pydantic import BaseModel, Field

from backend.config import get_settings
from backend.services.llm_client import LLMError, generate_json
from backend.services.prompt_safety import wrap_claim

logger = logging.getLogger(__name__)


class InvestigatorVerdictSchema(BaseModel):
    """Pydantic output schema for InvestigatorAgent."""

    verdict: Literal["True", "False", "Misleading", "Unverified"]
    confidence: float = Field(ge=0.0, le=1.0)
    reasoning: str
    severity: Literal["Low", "Medium", "High"] = "Medium"


class InvestigatorAgent:
    """Agent responsible for investigating claims and providing structured verdicts."""

    def __init__(self) -> None:
        s = get_settings()
        if s.has_llm:
            logger.info("[InvestigatorAgent] Initialized with model=%s", s.LLM_MODEL)
        else:
            logger.info("[InvestigatorAgent] Initialized without LLM_API_KEY")

    def can_process(self) -> bool:
        """Return True if an LLM API key is available for live calls."""
        return get_settings().has_llm

    async def investigate(self, claim_text: str, evidence_json: Dict) -> Dict:
        """Investigate a claim and return a structured verdict dict."""
        fallback_response: Dict = {
            "verdict": "Unverified",
            "confidence": 0.5,
            "reasoning": "Unable to determine verdict due to insufficient or unclear evidence.",
            "severity": "Medium",
        }
        s = get_settings()
        if s.DEMO_MODE:
            fallback_response["demo"] = True

        if not self.can_process():
            return fallback_response

        wrapped_claim = wrap_claim(claim_text or "")
        prompt = (
            "You are an expert fact-checker. Analyze the claim inside <claim> tags "
            "and the gathered evidence, then provide a verdict.\n\n"
            f"{wrapped_claim}\n\n"
            f"Supporting Evidence:\n{json.dumps(evidence_json.get('supporting_evidence', []), indent=2)}\n\n"
            f"Refuting Evidence:\n{json.dumps(evidence_json.get('refuting_evidence', []), indent=2)}\n\n"
            f"Overall Evidence Confidence: {evidence_json.get('overall_evidence_confidence', 0.5)}"
        )
        try:
            verdict_obj = await generate_json(
                prompt,
                InvestigatorVerdictSchema,
                system="You are an impartial fact-checking judge.",
            )
            return verdict_obj.model_dump()
        except LLMError:
            raise
        except Exception as exc:
            logger.error("[InvestigatorAgent] Unexpected error: %s", exc)
            return fallback_response

    async def process(self, claim_text: str, evidence_json: Dict) -> Dict:
        """Process a claim investigation."""
        return await self.investigate(claim_text, evidence_json)
