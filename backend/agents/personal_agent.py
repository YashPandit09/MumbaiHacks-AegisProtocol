"""
Personal Watch Agent
====================
Monitors the web and social media for threats to VIP profiles.
Detects impersonation, doxxing, and smear campaigns.
"""

import asyncio
import logging
from datetime import timedelta
from typing import Dict, List, Any, Optional
from ddgs import DDGS
from apify_client import ApifyClient

from backend.config import get_settings


logger = logging.getLogger(__name__)

# Keep Apify / search client / ddgs / primp logging at WARNING (no noisy INFO logs)
logging.getLogger("apify").setLevel(logging.WARNING)
logging.getLogger("apify_client").setLevel(logging.WARNING)
logging.getLogger("primp").setLevel(logging.WARNING)
logging.getLogger("ddgs").setLevel(logging.WARNING)


def _twitter_actor_id() -> str:
    """Twitter actor id, configurable via APIFY_TWITTER_ACTOR env var."""
    return get_settings().APIFY_TWITTER_ACTOR


class PersonalWatchAgent:
    """
    The Personal Watch Agent monitors mentions of VIPs across the web and social media.

    Key Features:
    - Web search using DuckDuckGo (no API key required)
    - Twitter search using Apify
    - AI-powered threat analysis
    - WhatsApp alerting for high-risk threats
    """

    def __init__(self):
        """Initialize the Personal Watch Agent."""
        # Apify client for Twitter scraping
        s = get_settings()
        apify_token = s.APIFY_TOKEN.get_secret_value() if s.has_apify else None
        if apify_token:
            self.apify_client = ApifyClient(apify_token)
        else:
            self.apify_client = None
            logger.warning("APIFY_TOKEN not configured — Twitter search will be disabled")

        logger.info("Personal Watch Agent initialized")

    def search_web_mentions(self, vip_name: str, max_results: int = 10) -> List[Dict[str, Any]]:
        """
        Search the web for mentions of the VIP using DuckDuckGo.

        Args:
            vip_name: Name of the VIP to search for
            max_results: Maximum number of results to return

        Returns:
            List of search results with title, link, and snippet
        """
        try:
            logger.info(f"Searching web for mentions of: {vip_name}")

            # Use DuckDuckGo search
            ddgs = DDGS()
            results = ddgs.text(vip_name, max_results=max_results)

            # Format results
            mentions = []
            for result in results:
                mentions.append(
                    {
                        "source": "Web",
                        "title": result.get("title", ""),
                        "url": result.get("href", ""),
                        "snippet": result.get("body", ""),
                        "content": f"{result.get('title', '')} - {result.get('body', '')}",
                    }
                )

            logger.info(f"Found {len(mentions)} web mentions")
            return mentions

        except Exception as e:
            logger.error(f"Error searching web mentions: {str(e)}")
            return []

    def search_social_mentions(
        self, vip_name: str, official_handle: Optional[str] = None, max_results: int = 10
    ) -> List[Dict[str, Any]]:
        """
        Search Twitter for mentions of the VIP, excluding their own posts.

        Args:
            vip_name: Name of the VIP to search for
            official_handle: VIP's official Twitter handle (to exclude their posts)
            max_results: Maximum number of results to return

        Returns:
            List of tweets mentioning the VIP
        """
        if not self.apify_client:
            logger.warning("Apify client not available - skipping Twitter search")
            return []

        try:
            logger.info(f"Searching Twitter for mentions of: {vip_name}")

            # Build search query - exclude VIP's own posts
            if official_handle:
                # Remove @ if present
                handle = official_handle.lstrip("@")
                query = f'"{vip_name}" -from:{handle}'
            else:
                query = f'"{vip_name}"'

            logger.info(f"Twitter query: {query}")

            # Run Apify Twitter scraper
            actor = self.apify_client.actor(_twitter_actor_id())
            run = actor.call(
                run_input={
                    "searchTerms": [query],
                    "maxTweets": max_results,
                    "includeSearchTerms": True,
                },
                run_timeout=timedelta(seconds=120),
                logger=None,
            )

            if not run:
                logger.error("Twitter scraper failed - no run information returned")
                return [], "failed: apify_run_error"

            status = run.status
            status_message = run.status_message or ""
            if (
                status == "FAILED"
                and status_message
                and any(token in status_message.lower() for token in ("quota", "limit", "monthly"))
            ):
                logger.error(f"Apify quota exceeded: {status_message}")
                return [], "failed: apify_quota_exceeded"

            if status != "SUCCEEDED":
                logger.error(f"Twitter scraper failed with status: {status} {status_message}")
                return [], "failed: apify_run_error"

            # Get results
            dataset_id = run.default_dataset_id
            if not dataset_id:
                logger.error("No dataset ID in Twitter scraper results")
                return [], "failed: apify_run_error"

            dataset = self.apify_client.dataset(dataset_id)
            result = dataset.list_items()
            items = result.items if hasattr(result, "items") else []
            items = items or []

            # Format results
            mentions = []
            for item in items:
                mentions.append(
                    {
                        "source": "Twitter",
                        "author": item.get("author", {}).get("userName", "Unknown"),
                        "content": item.get("text", ""),
                        "url": item.get("url", ""),
                        "likes": item.get("likeCount", 0),
                        "retweets": item.get("retweetCount", 0),
                    }
                )

            logger.info(f"Found {len(mentions)} Twitter mentions")
            return mentions, "ok"

        except Exception as e:
            logger.error(f"Error searching Twitter mentions: {type(e).__name__}")
            return [], "failed: apify_run_error"

    async def scan_async(self, vip_profile: Dict[str, Any]) -> Dict[str, Any]:
        """Async scan for a VIP profile using `analyze_security_risk_async`."""
        vip_name = vip_profile.get("name", "")
        official_handles = vip_profile.get("official_handles", {})
        twitter_handle = official_handles.get("twitter")

        logger.info(f"🔍 Starting Personal Watch scan for: {vip_name}")

        web_mentions: List[Dict[str, Any]] = []
        twitter_mentions: List[Dict[str, Any]] = []
        source_status: Dict[str, str] = {}

        # web (duckduckgo)
        try:
            web_mentions = await asyncio.to_thread(self.search_web_mentions, vip_name)
            source_status["web"] = "ok" if web_mentions else "failed: no items returned"
        except Exception as exc:  # noqa: BLE001
            source_status["web"] = f"failed: {type(exc).__name__}"
            web_mentions = []

        # twitter (Apify)
        if not self.apify_client:
            source_status["twitter"] = "skipped: not configured"
        else:
            try:
                twitter_mentions, ts = await asyncio.to_thread(
                    self.search_social_mentions, vip_name, twitter_handle
                )
                source_status["twitter"] = ts
            except Exception as exc:  # noqa: BLE001
                source_status["twitter"] = f"failed: {type(exc).__name__}"
                twitter_mentions = []

        all_mentions = web_mentions + twitter_mentions

        analyzed_threats: List[Dict[str, Any]] = []
        if all_mentions:
            from backend.services.intelligence import analyze_security_risk_async

            analyzed_threats = await analyze_security_risk_async(all_mentions, vip_name)

        high_risk_threats = [t for t in analyzed_threats if t.get("risk_level") == "HIGH"]
        medium_risk_threats = [t for t in analyzed_threats if t.get("risk_level") == "MEDIUM"]

        alerts_sent = 0
        if high_risk_threats and vip_profile.get("phone_number"):
            try:
                from backend.services.notifier import send_security_alert

                phone_number = vip_profile.get("phone_number")
                for threat in high_risk_threats:
                    content = threat.get("content", "") or threat.get("title", "")
                    if send_security_alert(
                        to_number=phone_number,
                        threat_type=threat.get("threat_type", "UNKNOWN"),
                        content_preview=content,
                        vip_name=vip_name,
                        use_whatsapp=True,
                    ):
                        alerts_sent += 1
            except Exception as e:
                logger.error(f"Failed to send alerts: {str(e)}")

        return {
            "vip_name": vip_name,
            "total_mentions": len(all_mentions),
            "web_mentions": len(web_mentions),
            "twitter_mentions": len(twitter_mentions),
            "source_status": source_status,
            "mentions": all_mentions,
            "threats": analyzed_threats,
            "high_risk_count": len(high_risk_threats),
            "medium_risk_count": len(medium_risk_threats),
            "low_risk_count": len(analyzed_threats)
            - len(high_risk_threats)
            - len(medium_risk_threats),
            "alerts_sent": alerts_sent,
        }

    def scan(self, vip_profile: Dict[str, Any]) -> Dict[str, Any]:
        """Synchronous scan wrapper (safe outside an active event loop)."""
        return asyncio.run(self.scan_async(vip_profile))


from functools import lru_cache


@lru_cache(maxsize=1)
def get_personal_watch_agent() -> PersonalWatchAgent:
    """Lazily construct and cache the PersonalWatchAgent singleton."""
    return PersonalWatchAgent()


async def process_personal_watch_async(vip_profile: Dict[str, Any]) -> Dict[str, Any]:
    """Async external interface for processing Personal Watch scans."""
    return await get_personal_watch_agent().scan_async(vip_profile)


def process_personal_watch(vip_profile: Dict[str, Any]) -> Dict[str, Any]:
    """
    External interface for processing Personal Watch scans.
    """
    return get_personal_watch_agent().scan(vip_profile)
