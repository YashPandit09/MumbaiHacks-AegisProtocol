"""
Intelligence Service using `backend.services.llm_client` (OpenAI-compatible API).

Handles sentiment analysis, defense statement generation, and security risk
analysis with Pydantic output schemas.
"""

from __future__ import annotations

import json
import logging
from typing import Any, Dict, List, Literal

from pydantic import BaseModel, Field

from backend.config import get_settings
from backend.services.llm_client import LLMError, LLMNotConfigured, generate_json, generate_text
from backend.services.prompt_safety import wrap_claim, wrap_untrusted
from backend.services.search_client import SearchProvider, get_search_provider

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Pydantic schemas
# ---------------------------------------------------------------------------


class SentimentItemSchema(BaseModel):
    sentiment_score: int = Field(ge=-100, le=100)
    is_threat: bool
    summary: str


class SentimentBatchSchema(BaseModel):
    items: List[SentimentItemSchema]


class SecurityThreatItemSchema(BaseModel):
    index: int = Field(ge=1)
    risk_level: Literal["HIGH", "MEDIUM", "LOW"]
    threat_type: Literal["IMPERSONATION", "DOXXING", "SMEAR", "GENERAL"]
    reason: str
    content: str = ""
    source: str = ""


class SecurityRiskBatchSchema(BaseModel):
    threats: List[SecurityThreatItemSchema]


def _demo_sentiment_items(text_items: List[str]) -> List[Dict[str, Any]]:
    return [
        {
            "sentiment_score": 0,
            "is_threat": False,
            "summary": "[DEMO] Analysis skipped (demo mode)",
            "demo": True,
        }
        for _ in text_items
    ]


async def analyze_sentiment_async(text_items: List[str]) -> List[Dict[str, Any]]:
    """Analyze a list of headlines/captions using `llm_client.generate_json`."""
    if not text_items:
        return []

    s = get_settings()
    if not s.has_llm:
        if s.DEMO_MODE:
            return _demo_sentiment_items(text_items)
        raise LLMNotConfigured("LLM API is not configured. Set LLM_API_KEY.")

    wrapped_items = wrap_untrusted("items", json.dumps(text_items), max_chars=4000)
    prompt = (
        "You are a Crisis Manager. Analyze each input post/headline below.\n"
        "For each item, return:\n"
        "- sentiment_score: integer from -100 (extremely negative) to 100 (extremely positive)\n"
        "- is_threat: boolean (true if PR crisis, fake news, boycott call, or reputation damage)\n"
        "- summary: concise 5-word summary\n\n"
        f"Input Items ({len(text_items)} items, preserve exact order):\n"
        f"{wrapped_items}"
    )

    parsed = await generate_json(
        prompt,
        SentimentBatchSchema,
        system="Return strict JSON matching the schema with an 'items' list matching input order.",
    )
    results = [item.model_dump() for item in parsed.items]

    if len(results) < len(text_items):
        for _ in range(len(text_items) - len(results)):
            results.append({"sentiment_score": 0, "is_threat": False, "summary": "No summary"})
    return results[: len(text_items)]


async def generate_defense_async(rumor_text: str) -> str:
    """Generate a pre-bunking or denial statement using `llm_client.generate_text`."""
    s = get_settings()
    if not s.has_llm:
        if s.DEMO_MODE:
            return f"[DEMO] Defense statement for rumor: {rumor_text[:100]}..."
        raise LLMNotConfigured("LLM API is not configured. Set LLM_API_KEY.")

    wrapped_rumor = wrap_claim(rumor_text or "")
    prompt = (
        "You are a PR Crisis Manager. A malicious rumor is spreading inside <claim> tags.\n"
        "Draft a dignified, legal-sounding, firm denial post (max 280 chars). "
        "Do not sound defensive; sound authoritative.\n\n"
        f"{wrapped_rumor}"
    )
    content = await generate_text(
        prompt,
        system="You draft concise, authoritative PR crisis responses.",
        max_tokens=300,
    )
    return content.strip()


async def analyze_security_risk_async(
    mentions: List[Dict[str, Any]], vip_name: str
) -> List[Dict[str, Any]]:
    """Analyze mentions for VIP security risks using `llm_client.generate_json`."""
    if not mentions:
        return []

    s = get_settings()
    if not s.has_llm:
        if s.DEMO_MODE:
            return [
                {
                    **mention,
                    "risk_level": "LOW",
                    "threat_type": "GENERAL",
                    "reason": "[DEMO] LLM not configured — security analysis skipped",
                    "demo": True,
                }
                for mention in mentions
            ]
        raise LLMNotConfigured("LLM API is not configured. Set LLM_API_KEY.")

    mentions_text = []
    for i, mention in enumerate(mentions):
        content = (
            mention.get("content", "") or mention.get("snippet", "") or mention.get("title", "")
        )
        source = mention.get("source", "Unknown")
        wrapped_content = wrap_untrusted("content", content, max_chars=200)
        mentions_text.append(f"{i + 1}. [{source}] {wrapped_content}")

    prompt = (
        f"You are an Executive Security Analyst protecting {vip_name}.\n"
        "Analyze each numbered mention below and classify risk_level (HIGH, MEDIUM, LOW), "
        "threat_type (IMPERSONATION, DOXXING, SMEAR, GENERAL), and reason.\n\n"
        + "\n".join(mentions_text)
    )

    try:
        parsed = await generate_json(
            prompt,
            SecurityRiskBatchSchema,
            system="Return strict JSON matching the schema.",
        )
    except LLMError:
        raise

    analyzed_threats: List[Dict[str, Any]] = []
    for threat in parsed.threats:
        idx = threat.index - 1
        if 0 <= idx < len(mentions):
            original = mentions[idx]
            analyzed_threats.append(
                {
                    **original,
                    "risk_level": threat.risk_level,
                    "threat_type": threat.threat_type,
                    "reason": threat.reason,
                    "analyzed": True,
                }
            )
    return analyzed_threats


def get_search_provider_instance() -> SearchProvider:
    """Get the configured search provider instance."""
    return get_search_provider()
