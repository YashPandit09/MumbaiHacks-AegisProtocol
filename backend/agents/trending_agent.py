"""
Phase 1 Trending Agent ingestion logic:
- Fetch paparazzi data from Apify Instagram scraper
- Fetch news headlines from Google News RSS
- Aggregate raw results without additional analysis
"""

from __future__ import annotations

import asyncio
import logging
from datetime import timedelta
from typing import Any, Dict, List, Optional
from urllib.parse import quote_plus

import feedparser
from apify_client import ApifyClient

from backend.config import get_settings


logger = logging.getLogger(__name__)

# Keep Apify / search client / primp / ddgs logging at WARNING (no noisy INFO logs)
logging.getLogger("apify").setLevel(logging.WARNING)
logging.getLogger("apify_client").setLevel(logging.WARNING)
logging.getLogger("primp").setLevel(logging.WARNING)
logging.getLogger("ddgs").setLevel(logging.WARNING)


class TrendingAgent:
    """Fetches raw data for Bollywood assets from Apify and Google News."""

    def __init__(self, client: Optional[ApifyClient] = None) -> None:
        settings = get_settings()
        token = settings.APIFY_TOKEN.get_secret_value() if settings.has_apify else None
        if client:
            self.client = client
        elif token:
            self.client = ApifyClient(token)
        else:
            self.client = None
            logger.warning("APIFY_TOKEN not configured — paparazzi fetches will be skipped.")

    # ------------------------------------------------------------------ #
    # Data sources
    # ------------------------------------------------------------------ #
    def fetch_paparazzi(
        self, instagram_url: str, timeout_seconds: int = 120
    ) -> tuple[List[Dict[str, Any]], str]:
        """Scrape the latest Instagram posts via Apify Paparazzi actor.

        Args:
            instagram_url: Instagram profile URL to scrape
            timeout_seconds: Maximum time to wait for scraper completion (default: 120s)

        Returns:
            (items, status) where status is one of "ok",
            "failed: apify_quota_exceeded", "failed: apify_run_error",
            "skipped: not configured".
        """
        if not instagram_url:
            logger.debug("No Instagram URL provided, skipping scrape")
            return [], "skipped: not configured"
        if not self.client:
            logger.warning("Apify client unavailable; skipping Instagram scrape.")
            return [], "skipped: not configured"

        try:
            logger.info(f"Starting Instagram scrape for: {instagram_url}")
            actor = self.client.actor("apidojo/instagram-scraper")

            logger.info(f"Calling Apify actor (timeout: {timeout_seconds}s)...")
            run = actor.call(
                run_input={
                    "startUrls": [{"url": instagram_url}],
                    "resultsType": "posts",
                    "resultsLimit": 15,
                },
                run_timeout=timedelta(seconds=timeout_seconds),
                logger=None,
            )

            if not run:
                logger.error("Apify run failed - no run information returned")
                return [], "failed: apify_run_error"

            run_id = run.actor_task_id
            status = run.status
            status_message = run.status_message or ""
            logger.info(f"Apify run started - ID: {run_id}, Status: {status}")

            # Quota / limit exceeded check (never log raw exception text)
            if status == "FAILED" and status_message and any(
                token in status_message.lower()
                for token in ("quota", "limit", "monthly")
            ):
                logger.error(f"Apify quota exceeded: {status_message}")
                return [], "failed: apify_quota_exceeded"

            # Wait for completion if not already finished
            if status not in ("SUCCEEDED", "FAILED", "ABORTED"):
                logger.info("Waiting for Apify run to complete...")
                try:
                    run = self.client.run(run_id).wait_for_finish(
                        wait_duration=timedelta(seconds=timeout_seconds)
                    )
                    status = run.status
                    status_message = run.status_message or ""
                except Exception as wait_error:
                    logger.error(f"Error waiting for run completion: {wait_error}")
                    return [], "failed: apify_run_error"

            if status != "SUCCEEDED":
                logger.error(
                    f"Apify run failed with status: {status} {status_message}"
                )
                return [], "failed: apify_run_error"

            dataset_id = run.default_dataset_id
            if not dataset_id:
                logger.error("No dataset ID found in Apify run result")
                return [], "failed: apify_run_error"

            dataset = self.client.dataset(dataset_id)
            result = dataset.list_items()
            items = result.items if hasattr(result, "items") else []
            items = items or []

            logger.info(f"Retrieved {len(items)} Instagram posts")

            posts: List[Dict[str, Any]] = []
            for item in items:
                try:
                    posts.append({
                        "caption": str(item.get("caption", "")) if item.get("caption") else "",
                        "url": str(item.get("url", "")) if item.get("url") else "",
                        "likes": int(item.get("likesCount", 0)),
                        "comments": int(item.get("commentsCount", 0)),
                        "taken_at": str(item.get("takenAt", "")),
                    })
                except (ValueError, TypeError) as item_error:
                    logger.warning(f"Error processing Instagram post: {item_error}")
                    continue

            return posts, "ok"

        except Exception as exc:
            logger.error(f"Failed to fetch paparazzi posts: {type(exc).__name__}")
            return [], "failed: apify_run_error"

        except TimeoutError:
            logger.error(f"Instagram scrape timed out after {timeout_seconds}s")
            return []
        except KeyError as key_error:
            logger.error(f"Missing expected field in Apify response: {key_error}")
            return []
        except Exception as exc:
            logger.error(f"Failed to fetch paparazzi posts: {type(exc).__name__} - {str(exc)}")
            return []

    def fetch_news(self, keyword: str, limit: int = 5) -> List[Dict[str, Any]]:
        """Fetch Google News (India) RSS headlines for the keyword."""
        if not keyword:
            return []

        feed_url = (
            "https://news.google.com/rss/search?"
            f"q={quote_plus(keyword)}&hl=en-IN&gl=IN&ceid=IN:en"
        )
        try:
            parsed = feedparser.parse(feed_url)
            entries = parsed.get("entries", [])[:limit]
            headlines: List[Dict[str, Any]] = []
            for entry in entries:
                source = entry.get("source")
                source_title = None
                if isinstance(source, dict):
                    source_title = source.get("title")
                headlines.append(
                    {
                        "title": entry.get("title"),
                        "link": entry.get("link"),
                        "published": entry.get("published"),
                        "source": source_title,
                    }
                )
            return headlines
        except Exception as exc:
            logger.error("Failed to fetch Google News for %s: %s", keyword, exc)
            return []

    def fetch_box_office(self, movie_name: str) -> Dict[str, Any]:
        """Scrape Box Office collections from Sacnilk."""
        if not movie_name:
            return {}
            
        try:
            # 1. Search for the movie on Sacnilk
            # Note: Direct Google scraping is brittle. In production, use a Search API.
            # For this MVP, we'll try a direct request to Sacnilk if we can guess the URL,
            # or just fail gracefully if we can't find it.
            # Let's try a direct search on Sacnilk if possible, or just return a mock for now
            # if we can't easily scrape Google results without getting blocked.
            #
            # Alternative: Scrape Sacnilk's search or home page?
            # Let's try to hit a likely URL pattern for Sacnilk
            # url = f"https://www.sacnilk.com/quicknews/{slug}"   # guess; not yet wired
            # This is a guess. Sacnilk URLs are tricky.
            
            # For reliability in this demo without a paid Search API:
            # We will return a "Pending" status or mock if we can't reach it.
            # But let's try a generic request.
            
            if get_settings().DEMO_MODE:
                return {
                    "source": "Sacnilk",
                    "status": "demo",
                    "net_india": "N/A",
                    "gross_worldwide": "N/A",
                    "demo": True,
                }
            return {}
            
        except Exception as e:
            logger.error(f"Box Office scrape failed: {e}")
            return {}

    def fetch_fan_wars(
        self, hashtag: str
    ) -> tuple[List[Dict[str, Any]], str]:
        """Scrape Twitter/X for fan war hashtags via Apify.

        Returns (tweets, status) where status is one of "ok",
        "failed: apify_quota_exceeded", "failed: apify_run_error",
        "skipped: not configured".
        """
        if not hashtag or not self.client:
            return [], "skipped: not configured"

        try:
            logger.info(f"Scraping Twitter for hashtag: {hashtag}")
            actor = self.client.actor("apidojo/tweet-scraper-v2")
            run = actor.call(
                run_input={
                    "searchTerms": [hashtag],
                    "maxItems": 20,
                    "sort": "Latest",
                },
                run_timeout=timedelta(seconds=120),
                logger=None,
            )

            if not run:
                logger.error("Apify run failed - no run information returned")
                return [], "failed: apify_run_error"

            status = run.status
            status_message = run.status_message or ""
            if status == "FAILED" and status_message and any(
                token in status_message.lower()
                for token in ("quota", "limit", "monthly")
            ):
                logger.error(f"Apify quota exceeded: {status_message}")
                return [], "failed: apify_quota_exceeded"

            if status != "SUCCEEDED":
                logger.error(
                    f"Apify run failed with status: {status} {status_message}"
                )
                return [], "failed: apify_run_error"

            dataset_id = run.default_dataset_id
            if not dataset_id:
                logger.error("No dataset ID found in Apify run result")
                return [], "failed: apify_run_error"

            dataset = self.client.dataset(dataset_id)
            result = dataset.list_items()
            items = result.items if hasattr(result, "items") else []
            items = items or []

            tweets: List[Dict[str, Any]] = []
            for item in items:
                tweets.append({
                    "text": item.get("text"),
                    "author": item.get("author", {}).get("userName"),
                    "retweets": item.get("retweetCount"),
                    "likes": item.get("likeCount"),
                    "url": item.get("url"),
                })
            return tweets, "ok"

        except Exception as e:
            logger.error(f"Fan War scrape failed: {type(e).__name__}")
            return [], "failed: apify_run_error"

    # ------------------------------------------------------------------ #
    # Public API
    # ------------------------------------------------------------------ #
    async def scan_async(
        self, asset_name: str, identifiers: Optional[Dict[str, Any]] = None
    ) -> Dict[str, Any]:
        """Async version of scan using `intelligence.analyze_sentiment_async`."""
        identifiers = identifiers or {}
        instagram_url = identifiers.get("instagram_url") or identifiers.get("instagram")
        hashtag = identifiers.get("hashtag")
        check_box_office = identifiers.get("box_office", False)

        paparazzi_items: List[Dict[str, Any]] = []
        news_items: List[Dict[str, Any]] = []
        box_office_data: Dict[str, Any] = {}
        fan_war_tweets: List[Dict[str, Any]] = []
        source_status: Dict[str, str] = {}

        # paparazzi (Instagram via Apify)
        if not instagram_url:
            source_status["instagram"] = "skipped: not configured"
        elif not self.client:
            source_status["instagram"] = "skipped: not configured"
        else:
            try:
                paparazzi_items, ps = await asyncio.to_thread(
                    self.fetch_paparazzi, instagram_url
                )
                source_status["instagram"] = ps
            except Exception as exc:  # noqa: BLE001
                source_status["instagram"] = f"failed: {type(exc).__name__}"
                paparazzi_items = []

        # news (web via Google News RSS)
        try:
            news_items = await asyncio.to_thread(self.fetch_news, asset_name)
            source_status["web"] = (
                "ok" if news_items else "failed: no items returned"
            )
        except Exception as exc:  # noqa: BLE001
            source_status["web"] = f"failed: {type(exc).__name__}"
            news_items = []

        # box_office
        if not check_box_office:
            source_status["box_office"] = "skipped: not requested"
        else:
            try:
                box_office_data = self.fetch_box_office(asset_name)
                source_status["box_office"] = (
                    "ok" if box_office_data else "failed: no data"
                )
            except Exception as exc:  # noqa: BLE001
                source_status["box_office"] = f"failed: {type(exc).__name__}"
                box_office_data = {}

        # fan_wars (Twitter/X via Apify)
        if not hashtag:
            source_status["twitter"] = "skipped: not configured"
        elif not self.client:
            source_status["twitter"] = "skipped: not configured"
        else:
            try:
                fan_war_tweets, fs = await asyncio.to_thread(
                    self.fetch_fan_wars, hashtag
                )
                source_status["twitter"] = fs
            except Exception as exc:  # noqa: BLE001
                source_status["twitter"] = f"failed: {type(exc).__name__}"
                fan_war_tweets = []

        analysis_queue: List[str] = []
        for item in news_items:
            analysis_queue.append(item.get("title", "") or "")
        for item in paparazzi_items:
            analysis_queue.append(item.get("caption", "") or "No caption")
        for item in fan_war_tweets:
            analysis_queue.append(item.get("text", "") or "No text")

        if analysis_queue:
            from backend.services.intelligence import analyze_sentiment_async

            results = await analyze_sentiment_async(analysis_queue)
            idx = 0
            for group in (news_items, paparazzi_items, fan_war_tweets):
                for item in group:
                    if idx < len(results) and isinstance(results[idx], dict):
                        item.update(results[idx])
                    idx += 1

        return {
            "asset_name": asset_name,
            "identifiers": identifiers,
            "sources": {
                "paparazzi": paparazzi_items,
                "news": news_items,
                "box_office": box_office_data,
                "fan_wars": fan_war_tweets,
            },
            "source_status": source_status,
            "counts": {
                "paparazzi": len(paparazzi_items),
                "news": len(news_items),
                "fan_wars": len(fan_war_tweets),
            },
        }

    def scan(self, asset_name: str, identifiers: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """Synchronous scan wrapper (safe outside an active event loop)."""
        return asyncio.run(self.scan_async(asset_name, identifiers))

    async def process_task_async(self, task: Dict[str, Any]) -> Dict[str, Any]:
        """Coordinator handoff entry point (A2): hunts news/sentiment for a target ticker."""
        target = str(task.get("target_ticker") or task.get("asset_name") or "").strip()
        if not target:
            return {"status": "failed", "error": "Missing target_ticker or asset_name"}

        query_name = target.replace(".NS", "").replace(".BO", "")
        scan_result = await self.scan_async(query_name, task.get("identifiers"))
        sources = scan_result.get("sources", {})
        articles = list(sources.get("news", []))

        negative_scores = [
            abs(int(a.get("sentiment_score", 0)))
            for a in articles
            if int(a.get("sentiment_score", 0)) < 0
        ]
        threats = [a for a in articles if a.get("is_threat")]
        panic_score = (
            min(100, int(sum(negative_scores) / max(1, len(negative_scores))))
            if negative_scores
            else 0
        )
        smoking_gun_found = bool(threats or panic_score >= 60)

        return {
            "status": "completed",
            "mode": task.get("mode", "hunt"),
            "target_ticker": target,
            "articles_analyzed": len(articles),
            "panic_score": panic_score,
            "smoking_gun_found": smoking_gun_found,
            "articles": articles,
            "sources": sources,
        }

    def process_task(self, task: Dict[str, Any]) -> Dict[str, Any]:
        """Synchronous Coordinator handoff wrapper."""
        return asyncio.run(self.process_task_async(task))

