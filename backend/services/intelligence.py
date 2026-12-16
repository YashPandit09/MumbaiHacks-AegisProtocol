"""
Intelligence Service using an LLM (OpenAI-compatible API, e.g. Groq).
Handles sentiment analysis and threat detection for the Trending Agent.
"""
import json
import logging
import time
from typing import List, Dict, Any, Optional

import requests

from backend.config import get_settings
from backend.services.search import SearchProvider, get_search_provider

settings = get_settings()
logger = logging.getLogger(__name__)

# Configuration
MAX_RETRIES = 3
RETRY_DELAY = 2  # seconds


def _llm_headers() -> dict:
    """Build authorization headers for LLM API calls."""
    if not settings.has_llm:
        return {}
    return {"Authorization": f"Bearer {settings.LLM_API_KEY.get_secret_value()}"}


def _llm_chat(messages: List[Dict[str, str]], model: Optional[str] = None) -> str:
    """Call the LLM chat completion endpoint and return the assistant message."""
    if not settings.has_llm:
        raise RuntimeError("LLM API key not configured")

    model_name = model or settings.LLM_MODEL
    url = f"{settings.LLM_BASE_URL.rstrip('/')}/chat/completions"
    payload = {
        "model": model_name,
        "messages": messages,
        "temperature": 0.3,
        "max_tokens": 1000,
    }
    for attempt in range(MAX_RETRIES):
        try:
            resp = requests.post(
                url,
                headers=_llm_headers(),
                json=payload,
                timeout=30,
            )
            resp.raise_for_status()
            data = resp.json()
            return data["choices"][0]["message"]["content"]
        except Exception as e:
            error_msg = str(e).lower()
            if attempt < MAX_RETRIES - 1:
                if "429" in error_msg or "rate limit" in error_msg:
                    time.sleep(RETRY_DELAY * (attempt + 1) * 2)
                    continue
                time.sleep(RETRY_DELAY * (attempt + 1))
                continue
            raise
    raise RuntimeError("LLM chat completion failed after all retries")


def _fallback_sentiment_items(text_items: List[str], demo: bool = False) -> List[Dict[str, Any]]:
    """Build neutral fallback sentiment items."""
    items: List[Dict[str, Any]] = []
    for _ in text_items:
        item = {
            "sentiment_score": 0,
            "is_threat": False,
            "summary": "Analysis skipped (no key)",
        }
        if demo:
            item["demo"] = True
        items.append(item)
    return items


def analyze_sentiment(text_items: List[str]) -> List[Dict[str, Any]]:
    """
    Analyze a list of text items (headlines, captions) using the LLM.
    Returns a list of analysis results matching the input order.
    """
    if not text_items:
        return []

    if not settings.has_llm:
        if settings.DEMO_MODE:
            return _fallback_sentiment_items(text_items, demo=True)
        logger.warning("Skipping LLM analysis (no key). Returning neutral mocks.")
        return _fallback_sentiment_items(text_items, demo=False)

    # Build a batch prompt
    prompt = """You are a Crisis Manager. Analyze the following social media posts/headlines.
For each item, determine:
1. sentiment_score: Integer from -100 (Extremely Negative/Hateful) to 100 (Extremely Positive).
2. is_threat: Boolean. True if it's a PR crisis, fake news, boycott call, or reputation damage. False if it's just news or gossip.
3. summary: A very short 5-word summary of the sentiment.

Input Items:
{items}

Return ONLY a raw JSON list of objects, one for each input item, in the exact same order.
Format:
[{"sentiment_score": -80, "is_threat": true, "summary": "Boycott campaign detected"}, ...]
""".format(items=json.dumps(text_items))

    for attempt in range(MAX_RETRIES):
        try:
            content = _llm_chat(
                [{"role": "user", "content": prompt}],
                model=settings.LLM_MODEL,
            )
            # Clean up response text to ensure valid JSON
            content = content.strip()
            if content.startswith("```json"):
                content = content[7:-3].strip()
            elif content.startswith("```"):
                content = content[3:-3].strip()

            analysis_results = json.loads(content)

            # Validate that we got a list of dicts
            if not isinstance(analysis_results, list):
                logger.warning(
                    f"LLM returned non-list type {type(analysis_results).__name__}, using fallbacks"
                )
                return _fallback_sentiment_items(text_items, demo=settings.DEMO_MODE)

            # Validate each result is a dict with required keys
            validated_results = []
            for i, item in enumerate(analysis_results):
                if not isinstance(item, dict):
                    validated_results.append(
                        _fallback_sentiment_items([text_items[i] if i < len(text_items) else ""], demo=settings.DEMO_MODE)[0]
                    )
                else:
                    # Ensure required keys exist with valid types
                    if "sentiment_score" not in item:
                        item["sentiment_score"] = 0
                    if "is_threat" not in item:
                        item["is_threat"] = False
                    if "summary" not in item:
                        item["summary"] = "No summary"
                    # Ensure sentiment_score is an integer
                    try:
                        item["sentiment_score"] = int(item["sentiment_score"])
                    except (ValueError, TypeError):
                        item["sentiment_score"] = 0
                    validated_results.append(item)

            analysis_results = validated_results

            # Validate length
            if len(analysis_results) != len(text_items):
                logger.warning(
                    f"LLM returned {len(analysis_results)} items, expected {len(text_items)}"
                )
                if len(analysis_results) < len(text_items):
                    analysis_results.extend(
                        _fallback_sentiment_items(
                            text_items[len(analysis_results) :], demo=settings.DEMO_MODE
                        )
                    )
                else:
                    analysis_results = analysis_results[: len(text_items)]

            logger.info(f"Successfully analyzed {len(text_items)} items")
            return analysis_results

        except Exception as e:
            error_msg = str(e).lower()
            if attempt < MAX_RETRIES - 1:
                if "429" in error_msg or "rate limit" in error_msg:
                    time.sleep(RETRY_DELAY * (attempt + 1) * 2)
                    continue
                time.sleep(RETRY_DELAY * (attempt + 1))
                continue
            logger.error(f"LLM sentiment analysis failed (attempt {attempt + 1}): {e}")

    # All retries exhausted
    logger.error(f"LLM sentiment analysis failed after {MAX_RETRIES} attempts")
    return _fallback_sentiment_items(text_items, demo=settings.DEMO_MODE)


def generate_defense(rumor_text: str) -> str:
    """
    Generate a pre-bunking or denial statement for a rumor.
    """
    if not settings.has_llm:
        if settings.DEMO_MODE:
            return f"[DEMO] Defense statement for rumor: {rumor_text[:100]}..."
        return "LLM API Key missing. Cannot generate defense."

    try:
        prompt = f"""You are a PR Crisis Manager.
A malicious rumor is spreading: "{rumor_text}".

Draft a dignified, legal-sounding, yet firm denial tweet (max 280 chars).
Do not sound defensive. Sound authoritative."""
        content = _llm_chat(
            [{"role": "user", "content": prompt}],
            model=settings.LLM_MODEL,
        )
        return content.strip()
    except Exception as e:
        logger.error(f"Defense generation failed: {e}")
        return "Error generating defense statement."


def analyze_security_risk(
    mentions: List[Dict[str, Any]], vip_name: str
) -> List[Dict[str, Any]]:
    """
    Analyze mentions for security risks using the LLM.

    Args:
        mentions: List of mentions (from web/social media)
        vip_name: Name of the VIP being protected

    Returns:
        List of analyzed threats with risk levels
    """
    if not mentions:
        return []

    if not settings.has_llm:
        if settings.DEMO_MODE:
            demo_threats = []
            for i, mention in enumerate(mentions):
                demo_threats.append(
                    {
                        **mention,
                        "risk_level": "LOW",
                        "threat_type": "GENERAL",
                        "reason": "[DEMO] LLM not configured — security analysis skipped",
                        "demo": True,
                    }
                )
            return demo_threats
        logger.warning("Skipping security analysis (no LLM key). Returning empty list.")
        return []

    # Prepare mentions for analysis
    mentions_text = []
    for i, mention in enumerate(mentions):
        content = mention.get("content", "") or mention.get("snippet", "") or mention.get("title", "")
        source = mention.get("source", "Unknown")
        mentions_text.append(f"{i+1}. [{source}] {content[:200]}")

    prompt = f"""You are an Executive Security Analyst protecting {vip_name}.
Analyze these mentions and identify security threats:

{chr(10).join(mentions_text)}

For each mention, determine:
1. **risk_level**: HIGH, MEDIUM, or LOW
2. **threat_type**: IMPERSONATION, DOXXING, SMEAR, or GENERAL
3. **reason**: Brief explanation of the threat
4. **content**: The original content
5. **source**: Where it came from

Criteria:
- **IMPERSONATION (HIGH)**: Someone pretending to be {vip_name}, fake accounts, scam links
- **DOXXING (HIGH)**: Private info leaked (address, phone, family details)
- **SMEAR (MEDIUM/HIGH)**: Coordinated negative campaign, false accusations
- **GENERAL (LOW)**: Normal news, fan posts, neutral mentions

Return ONLY a JSON array of threat objects, one for each mention:
[{"index": 1, "risk_level": "HIGH", "threat_type": "IMPERSONATION", "reason": "...", "content": "...", "source": "..."}, ...]
"""

    try:
        content = _llm_chat(
            [{"role": "user", "content": prompt}],
            model=settings.LLM_MODEL,
        )
        # Clean up response text
        content = content.strip()
        if content.startswith("```json"):
            content = content[7:-3].strip()
        elif content.startswith("```"):
            content = content[3:-3].strip()

        threats = json.loads(content)

        # Merge with original mention data
        analyzed_threats = []
        for threat in threats:
            idx = threat.get("index", 1) - 1
            if 0 <= idx < len(mentions):
                original = mentions[idx]
                analyzed_threats.append(
                    {
                        **original,
                        "risk_level": threat.get("risk_level", "LOW"),
                        "threat_type": threat.get("threat_type", "GENERAL"),
                        "reason": threat.get("reason", "No specific threat detected"),
                        "analyzed": True,
                    }
                )

        logger.info(f"Analyzed {len(analyzed_threats)} threats")
        return analyzed_threats

    except Exception as e:
        logger.error(f"Security analysis failed: {str(e)}")
        return [
            {
                **mention,
                "risk_level": "LOW",
                "threat_type": "GENERAL",
                "reason": "Analysis failed",
                "analyzed": False,
            }
            for mention in mentions
        ]


def get_search_provider_instance() -> SearchProvider:
    """Get the configured search provider instance."""
    return get_search_provider()
