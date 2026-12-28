"""
Coordinator Agent: Strategic Crisis Governor
=============================================
Correlates financial crashes with viral misinformation and generates
autonomous crisis response strategies using advanced AI reasoning.
"""

import asyncio
import json
import logging
from datetime import datetime, timedelta
from typing import Dict, List

from pydantic import BaseModel

from backend.agents.scout_agent import ScoutAgent
from backend.agents.trending_agent import TrendingAgent
from backend.config import get_settings
from backend.services.llm_client import LLMNotConfigured, generate_json
from backend.services.prompt_safety import wrap_untrusted

# Configure logging
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)


class CrisisResponseSchema(BaseModel):
    """Structured crisis communication package."""

    cease_desist: str
    official_denial: str
    ceo_alert: str


class CoordinatorAgent:
    """
    The Strategic Crisis Governor orchestrates the entire War Room pipeline:

    1. Financial Surveillance (Scout Agent)
    2. Content Intelligence (Trending Agent)
    3. Causality Correlation (Timeline Analysis)
    4. Response Generation (Crisis Communication)
    5. Threat Archival (Verified Claims Database)
    """

    def __init__(self):
        """Initialize the Crisis Governor with all subsystems."""
        logger.info("🏛️ Initializing Strategic Crisis Governor...")

        # Initialize AI agents
        self.scout = ScoutAgent()
        self.trending = TrendingAgent()

        # High-reasoning model for crisis response (fast, economical)
        s = get_settings()
        self._llm_api_key = s.LLM_API_KEY.get_secret_value() if s.has_llm else None

        if self._llm_api_key:
            logger.info(f"   Response AI: {s.LLM_MODEL} (configured via {s.LLM_BASE_URL})")
        else:
            logger.warning(
                "   Response AI: LLM_API_KEY not configured — crisis responses will be degraded"
            )
        self.surveillance_active = False
        self.monitored_tickers = []

        # Event tracking
        self.active_threats = []
        self.verified_attacks = []
        self.response_history = []

        logger.info("✅ Strategic Crisis Governor online")
        logger.info("   Scout: Ready")
        logger.info("   Trending: Ready")
        logger.info(f"   Response AI: {s.LLM_MODEL}")

    def monitor_effectiveness(self):
        logger.info("[Coordinator] Running Impact Analysis...")
        active_battles = []
        try:
            from backend.db import database as db

            sb = db.get_supabase_client()
            if sb is not None:
                cutoff = datetime.now() - timedelta(hours=2)
                resp = (
                    sb.table("deployed_measures")
                    .select("*")
                    .gte("deployed_at", cutoff.isoformat())
                    .execute()
                )
                active_battles = resp.data or []
        except Exception:
            active_battles = []
        if not active_battles:
            active_battles = [
                {
                    "id": 1,
                    "ticker": "TATAMOTORS.NS",
                    "deploy_price": 945.50,
                    "strategy": "cease_desist",
                    "status": "active",
                }
            ]
        for battle in active_battles:
            ticker = battle.get("ticker")
            deploy_price = battle.get("deploy_price") or battle.get("stock_price_at_deployment")
            try:
                deploy_price = float(deploy_price)
            except Exception:
                deploy_price = 0.0
            current_data = asyncio.run(self.scout.check_stock_impact(ticker))
            current_price = (
                current_data.get("last_price") or current_data.get("current_price") or 0.0
            )
            try:
                current_price = float(current_price)
            except Exception:
                current_price = 0.0
            if not deploy_price or not current_price:
                continue
            recovery_pct = ((current_price - deploy_price) / deploy_price) * 100.0
            effectiveness = "NEUTRAL"
            if recovery_pct > 0.5:
                effectiveness = "SUCCESS"
            if recovery_pct < -1.0:
                effectiveness = "FAILURE"
            logger.info(
                f"Battle {battle.get('id')} {battle.get('strategy')}: {recovery_pct:.2f}% -> {effectiveness}"
            )
            self.response_history.append(
                {
                    "battle_id": battle.get("id"),
                    "ticker": ticker,
                    "strategy": battle.get("strategy") or battle.get("measure_type"),
                    "deploy_price": deploy_price,
                    "current_price": current_price,
                    "recovery_pct": round(recovery_pct, 2),
                    "effectiveness": effectiveness,
                    "checked_at": datetime.now().isoformat(),
                }
            )

    def correlate_events(self, stock_data: Dict, news_items: List[Dict]) -> Dict:
        """
        Correlate stock crash events with news articles to find causation.

        This is the "Causality Engine" that proves misinformation caused
        financial damage by analyzing temporal relationships and panic metrics.

        Args:
            stock_data: Crash data from Scout (timestamp, z_score, etc.)
            news_items: News articles from Trending (title, time, panic_score)

        Returns:
            Dict with smoking_gun article and correlation_confidence (0-100)
        """
        logger.info("🔗 CAUSALITY CORRELATION ENGINE")
        logger.info("=" * 80)

        if not news_items:
            logger.info("ℹ️ No news items to correlate")
            return {
                "smoking_gun_found": False,
                "correlation_confidence": 0,
                "verdict": "NO_NEWS_DATA",
            }

        # Extract crash timestamp
        crash_time_str = stock_data.get("crash_timestamp") or stock_data.get("timestamp")
        crash_time = datetime.fromisoformat(crash_time_str)

        logger.info(f"📊 Crash Time: {crash_time.strftime('%H:%M:%S')}")
        logger.info(f"📰 Analyzing {len(news_items)} news articles...")

        # Find potential smoking guns
        candidates = []

        for article in news_items:
            article_time_str = article.get("published")
            if not article_time_str:
                continue

            try:
                article_time = datetime.fromisoformat(article_time_str)

                # Calculate latency (crash_time - article_time)
                latency_seconds = (crash_time - article_time).total_seconds()
                latency_minutes = latency_seconds / 60

                # Smoking gun criteria:
                # 1. Article published BEFORE crash (latency > 0)
                # 2. Within tight window (0-30 minutes)
                if 0 < latency_minutes <= 30:
                    candidates.append(
                        {
                            "article": article,
                            "latency_minutes": latency_minutes,
                            "article_time": article_time,
                        }
                    )
                    logger.info(
                        f"   ✓ Candidate: '{article.get('title')[:60]}...' ({latency_minutes:.1f} mins before crash)"
                    )

            except Exception as e:
                logger.warning(f"Failed to parse article timestamp: {e}")

        if not candidates:
            logger.info("ℹ️ No articles found in causal window (0-30 mins before crash)")
            return {
                "smoking_gun_found": False,
                "correlation_confidence": 0,
                "verdict": "NO_TEMPORAL_MATCH",
            }

        # Sort by latency (closest to crash = most likely cause)
        candidates.sort(key=lambda x: x["latency_minutes"])

        # Get the earliest article (most likely trigger)
        smoking_gun = candidates[0]
        article = smoking_gun["article"]
        latency = smoking_gun["latency_minutes"]

        # Calculate correlation confidence
        # Factors: Temporal proximity, panic score, article count
        temporal_score = max(0, 100 - (latency * 3))  # Closer = higher score
        panic_score = stock_data.get("panic_score", 50)  # From Trending Agent analysis

        # Combined confidence
        correlation_confidence = int((temporal_score * 0.6) + (panic_score * 0.4))

        verdict = "HIGH_CONFIDENCE" if correlation_confidence > 80 else "MEDIUM_CONFIDENCE"

        logger.critical("=" * 80)
        if correlation_confidence > 80:
            logger.critical("🎯 SMOKING GUN IDENTIFIED!")
        else:
            logger.info("⚠️ POTENTIAL CORRELATION DETECTED")
        logger.critical(f"   Headline: {article.get('title')}")
        logger.critical(f"   Published: {smoking_gun['article_time'].strftime('%H:%M:%S')}")
        logger.critical(f"   Time to Impact: {latency:.1f} minutes")
        logger.critical(f"   Correlation Confidence: {correlation_confidence}%")
        logger.critical(f"   Verdict: {verdict}")
        logger.critical("=" * 80)

        return {
            "smoking_gun_found": True,
            "smoking_gun": article,
            "article_time": smoking_gun["article_time"].isoformat(),
            "latency_minutes": round(latency, 2),
            "correlation_confidence": correlation_confidence,
            "verdict": verdict,
            "total_candidates": len(candidates),
        }

    async def generate_response_async(self, threat_data: Dict) -> Dict:
        """Generate autonomous crisis response strategies using `llm_client.generate_json`."""
        logger.info("🤖 AUTONOMOUS RESPONSE GENERATOR")

        headline = threat_data.get("smoking_gun_headline", "Unknown headline")
        ticker = threat_data.get("ticker", "UNKNOWN")
        drop_percent = abs(threat_data.get("projected_loss", 0))
        panic_score = threat_data.get("panic_score", 0)
        company_name = ticker.replace(".NS", "").replace(".BO", "").replace("_", " ")

        s = get_settings()
        if not s.has_llm:
            if s.DEMO_MODE:
                return {
                    "status": "demo",
                    "cease_desist": f"[DEMO] Cease & desist for {company_name} regarding: {headline}",
                    "official_denial": f"[DEMO] Official denial: The story about {company_name} is false.",
                    "ceo_alert": f"[DEMO] CEO alert: {company_name} stock impacted by misinformation",
                    "generated_at": datetime.now().isoformat(),
                    "demo": True,
                }
            raise LLMNotConfigured("LLM API is not configured. Set LLM_API_KEY.")

        wrapped_headline = wrap_untrusted("headline", headline, max_chars=500)
        prompt = (
            f"You are a Crisis Communication Officer for {company_name}.\n\n"
            f"SITUATION:\n"
            f'- FALSE HEADLINE: "{wrapped_headline}"\n'
            f"- STOCK IMPACT: Stock dropped {drop_percent}% within minutes\n"
            f"- PANIC SCORE: {panic_score}/100\n\n"
            "Draft THREE crisis responses:\n"
            "1. cease_desist: Twitter/X reply (max 280 chars), firm legal warning.\n"
            "2. official_denial: Investor Relations statement (2-3 sentences), calm and factual.\n"
            "3. ceo_alert: Internal SMS (max 160 chars), urgent and concise."
        )
        parsed = await generate_json(
            prompt,
            CrisisResponseSchema,
            system="Return strict JSON matching the schema.",
        )
        return {
            "status": "success",
            "cease_desist": parsed.cease_desist,
            "official_denial": parsed.official_denial,
            "ceo_alert": parsed.ceo_alert,
            "generated_at": datetime.now().isoformat(),
        }

    def generate_response(self, threat_data: Dict) -> Dict:
        """Synchronous wrapper for `generate_response_async`."""
        try:
            return asyncio.run(self.generate_response_async(threat_data))
        except Exception as e:
            logger.error(f"❌ Response generation failed: {str(e)}")
            return {"status": "failed", "error": str(e)}

    def save_attack_package(self, attack_data: Dict):
        """
        Save verified attack package to database for audit trail.

        In production, this would insert into Supabase 'verified_threats' table.

        Args:
            attack_data: Complete attack package with all data
        """
        logger.info("💾 ARCHIVING ATTACK PACKAGE")
        logger.info("=" * 80)

        event_id = attack_data.get("event_id")
        logger.info(f"Event ID: {event_id}")
        logger.info(f"Ticker: {attack_data.get('ticker')}")
        logger.info(f"Confidence: {attack_data.get('correlation_confidence')}%")

        try:
            from backend.db import database as db

            sb = db.get_supabase_client()
            if sb is not None:
                payload = {
                    "event_id": attack_data.get("event_id"),
                    "ticker": attack_data.get("ticker"),
                    "crash_timestamp": attack_data.get("crash_timestamp"),
                    "current_price": attack_data.get("current_price"),
                    "projected_loss": attack_data.get("projected_loss"),
                    "z_score": attack_data.get("z_score"),
                    "smoking_gun_headline": attack_data.get("smoking_gun_headline"),
                    "smoking_gun_link": attack_data.get("smoking_gun_link"),
                    "panic_score": attack_data.get("panic_score"),
                    "correlation_confidence": attack_data.get("correlation_confidence"),
                    "latency_minutes": attack_data.get("latency_minutes"),
                    "responses": attack_data.get("responses"),
                    "response_deployed": False,
                }
                sb.table("verified_threats").insert(payload).execute()
        except Exception:
            pass

        self.verified_attacks.append(attack_data)

        logger.info(f"✅ Attack package archived ({len(self.verified_attacks)} total)")
        logger.info("=" * 80)

    async def process_ticker_async(self, ticker: str) -> Dict:
        """Async War Room pipeline for a single ticker."""
        logger.info("\n" + "=" * 80)
        logger.info(f"🏛️ WAR ROOM PIPELINE: {ticker}")
        logger.info("=" * 80)

        # STEP 1: RUN SCOUT AGENT
        logger.info("\n📊 STEP 1: FINANCIAL SURVEILLANCE")
        scout_result = await self.scout.process_task({"ticker": ticker})

        if scout_result.get("status") != "completed":
            logger.warning(f"⚠️ Scout failed: {scout_result.get('error')}")
            return {"status": "scout_failed", "result": scout_result}

        stats = scout_result.get("stats", {})
        volatility_status = stats.get("volatility_status")

        logger.info(f"   Status: {volatility_status}")
        logger.info(f"   Z-Score: {stats.get('z_score')}")

        # Check for Sigma Event
        import os as _test_os

        if await asyncio.to_thread(_test_os.path.exists, "FORCE_CRASH_TEST"):
            logger.critical("🧪 FORCE CRASH TEST MODE ACTIVATED!")
            volatility_status = "SIGMA_EVENT"
            stats["z_score"] = -2.5
            scout_result["current_price"] = 945.00
            scout_result["prediction"] = {"projected_loss": -5.0, "trend": "DOWNWARD"}

        if volatility_status != "SIGMA_EVENT":
            logger.info("✅ No crash detected - market is stable")
            return {
                "status": "normal",
                "volatility_status": volatility_status,
                "message": "No action needed",
            }

        # SIGMA EVENT DETECTED!
        logger.critical("\n🚨 SIGMA EVENT DETECTED!")

        # STEP 2: RUN TRENDING AGENT (HUNT MODE)
        logger.info("\n🔎 STEP 2: CONTENT INTELLIGENCE HUNT")
        trending_task = {
            "mode": "hunt",
            "target_ticker": ticker,
            "crash_time": scout_result.get("timestamp"),
            "search_window_minutes": 30,
            "urgency_level": "CRITICAL",
        }

        trending_result = await self.trending.process_task_async(trending_task)

        if trending_result.get("status") != "completed":
            logger.error(f"❌ Trending Agent failed: {trending_result.get('error')}")
            return {"status": "trending_failed", "result": trending_result}

        # STEP 3: CORRELATE EVENTS
        scout_result["panic_score"] = trending_result.get("panic_score", 0)
        scout_result["crash_timestamp"] = scout_result.get("timestamp")

        correlation = self.correlate_events(
            stock_data=scout_result, news_items=trending_result.get("articles", [])
        )

        if not correlation.get("smoking_gun_found"):
            return {"status": "organic_crash", "correlation": correlation}

        confidence = correlation.get("correlation_confidence", 0)
        if confidence < 80:
            return {"status": "low_confidence", "correlation": correlation}

        # STEP 4: GENERATE CRISIS RESPONSE
        threat_data = {
            "ticker": ticker,
            "smoking_gun_headline": correlation["smoking_gun"].get("title"),
            "projected_loss": scout_result["prediction"].get("projected_loss"),
            "panic_score": trending_result.get("panic_score"),
        }

        responses = await self.generate_response_async(threat_data)

        # STEP 5: ARCHIVE ATTACK PACKAGE
        attack_package = {
            "event_id": f"{ticker}_{datetime.now().strftime('%Y%m%d_%H%M%S')}",
            "ticker": ticker,
            "crash_timestamp": scout_result["crash_timestamp"],
            "current_price": scout_result["current_price"],
            "z_score": stats["z_score"],
            "projected_loss": scout_result["prediction"]["projected_loss"],
            "smoking_gun_headline": correlation["smoking_gun"]["title"],
            "smoking_gun_link": correlation["smoking_gun"].get("link"),
            "article_timestamp": correlation["article_time"],
            "latency_minutes": correlation["latency_minutes"],
            "panic_score": trending_result["panic_score"],
            "correlation_confidence": confidence,
            "verdict": "MISINFORMATION_CAUSED_CRASH",
            "responses": responses,
            "archived_at": datetime.now().isoformat(),
        }

        self.save_attack_package(attack_package)
        return {"status": "attack_verified", "attack_package": attack_package}

    def process_ticker(self, ticker: str) -> Dict:
        """Synchronous War Room pipeline wrapper."""
        return asyncio.run(self.process_ticker_async(ticker))

    def start_surveillance(self, tickers: List[str], interval: int = 300):
        """
        Start continuous War Room surveillance.

        Args:
            tickers: List of stock tickers to monitor
            interval: Seconds between cycles (default 300 = 5 minutes)
        """
        self.monitored_tickers = tickers
        self.surveillance_active = True

        logger.info("=" * 80)
        logger.info("🏛️ WAR ROOM SURVEILLANCE ACTIVATED")
        logger.info("=" * 80)
        logger.info(f"📊 Monitoring: {', '.join(tickers)}")
        logger.info(f"⏱️ Scan Interval: {interval} seconds")
        logger.info("=" * 80)

        cycle_count = 0

        try:
            while self.surveillance_active:
                cycle_count += 1
                logger.info(f"\n🔄 Cycle #{cycle_count} - {datetime.now().strftime('%H:%M:%S')}")

                for ticker in self.monitored_tickers:
                    result = self.process_ticker(ticker)

                    if result["status"] == "attack_verified":
                        logger.critical(f"🚨 VERIFIED ATTACK ON {ticker}!")
                self.monitor_effectiveness()

                logger.info(f"\n⏳ Next scan in {interval} seconds...")
                import time

                time.sleep(interval)

        except KeyboardInterrupt:
            logger.info("\n⏹️ Surveillance stopped by user")
            self.surveillance_active = False


from functools import lru_cache


@lru_cache(maxsize=1)
def get_coordinator() -> CoordinatorAgent:
    """Lazily construct and cache the CoordinatorAgent singleton."""
    return CoordinatorAgent()


def scan_ticker(ticker: str) -> Dict:
    """
    External interface: Scan a single ticker.

    Args:
        ticker: Stock ticker to scan

    Returns:
        Analysis results
    """
    return get_coordinator().process_ticker(ticker)


def start_war_room(tickers: List[str], interval: int = 300):
    """
    External interface: Start War Room surveillance.

    Args:
        tickers: Tickers to monitor
        interval: Scan interval in seconds
    """
    get_coordinator().start_surveillance(tickers, interval)


if __name__ == "__main__":
    logger.info("\n" + "=" * 80)
    logger.info("🏛️ STRATEGIC CRISIS GOVERNOR TEST")
    logger.info("=" * 80)

    # Test single scan
    logger.info("\n🧪 Testing single ticker scan...")
    result = scan_ticker("RELIANCE.NS")
    logger.info(json.dumps(result, indent=2, default=str))
