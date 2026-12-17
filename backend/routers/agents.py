"""Agent API routes (Scout, Trending, Personal Watch, Defense).

Endpoints (mounted under /api, no /api prefix here):
- POST /trending/scan
- GET /trending-news
- POST /scout/analyze
- POST /personal/scan
- POST /defense/generate
"""

import logging
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from typing import Dict, Optional
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from backend.config import get_settings
from backend.agents.scout_agent import ScoutAgent, MarketDataUnavailable
from backend.agents.trending_agent import TrendingAgent
from backend.agents.personal_agent import process_personal_watch_async
from backend.services.alerts import check_critical_threats
from backend.services.intelligence import generate_defense_async
from backend.services.llm_client import LLMError

logger = logging.getLogger(__name__)

router = APIRouter(tags=["agents"])


class TrendingScanRequest(BaseModel):
    """Request body for the Trending Agent scan endpoint."""
    asset_name: str
    identifiers: Optional[Dict] = None


class ScoutAnalyzeRequest(BaseModel):
    """Request body for Scout stock analysis."""
    ticker: str


class DefenseRequest(BaseModel):
    """Request body for generating a defense statement."""
    rumor_text: str


class PersonalScanRequest(BaseModel):
    """Request model for Personal Watch scan."""
    name: str
    official_handles: Optional[Dict[str, str]] = None
    phone_number: Optional[str] = None


@router.post("/trending/scan")
async def trending_scan(request: TrendingScanRequest):
    """Trigger the Bollywood Trending Agent ingestion pass.

    Returns raw paparazzi + news data + critical alerts.
    """
    logger.info(f"[API] POST /trending/scan - asset={request.asset_name}")

    # Fail safely if LLM is not configured and we are not in demo mode
    settings = get_settings()
    if not settings.has_llm and not settings.DEMO_MODE:
        raise HTTPException(
            status_code=503,
            detail={
                "error": "LLM API is not configured. Set LLM_API_KEY or enable DEMO_MODE.",
                "code": "llm_not_configured",
            },
        )

    try:
        agent = TrendingAgent()
        result = await agent.scan_async(request.asset_name, request.identifiers)

        # Check for critical threats
        try:
            alerts = check_critical_threats(result)
        except Exception as e:
            logger.error(f"[API] Critical threats check failed: {e}")
            alerts = []
        result["alerts"] = alerts
        settings = get_settings()
        if settings.DEMO_MODE and not settings.has_llm:
            result["demo"] = True

        return result
    except LLMError:
        raise
    except Exception as e:
        logger.error(f"[API] Trending scan failed: {e}")
        raise HTTPException(status_code=500, detail=f"Trending scan failed: {str(e)}")


@router.get("/trending-news")
async def get_trending_news():
    """Fetch live trending stock market news from Google News RSS."""
    logger.info("[API] GET /trending-news")

    try:
        trending = TrendingAgent()

        search_queries = [
            "Indian stock market",
            "Reliance Industries",
            "Tata Motors",
            "Infosys",
            "US stock market",
            "Apple",
            "Tesla",
            "Microsoft",
        ]

        all_articles = []

        for query in search_queries:
            # Fetch news from last 24 hours via Google News RSS
            articles = trending.fetch_news(query, limit=10)
            all_articles.extend(articles)

        # Filter to last 24h using the published field (parse safely; keep if unparseable)
        cutoff = datetime.now(timezone.utc) - timedelta(hours=24)
        filtered_articles = []
        for article in all_articles:
            published = article.get("published")
            if not published:
                filtered_articles.append(article)
                continue
            try:
                pub_dt = parsedate_to_datetime(published)
                if pub_dt.tzinfo is None:
                    pub_dt = pub_dt.replace(tzinfo=timezone.utc)
                if pub_dt >= cutoff:
                    filtered_articles.append(article)
            except Exception:
                # Keep item if date is unparseable
                filtered_articles.append(article)
        all_articles = filtered_articles

        # Remove duplicates based on title
        unique_articles = {article['title']: article for article in all_articles}.values()

        # Sort by publication time (newest first) and take top 4
        sorted_articles = sorted(
            unique_articles,
            key=lambda x: x.get('published', ''),
            reverse=True,
        )[:4]

        # Format for frontend
        news_items = []
        for article in sorted_articles:
            news_items.append({
                'title': article.get('title', 'No title'),
                'link': article.get('link', '#'),
                'time': article.get('age_minutes', 0),
                'source': 'Market News',
            })

        logger.info(f"[API] Returning {len(news_items)} trending news articles")
        return {"items": news_items, "count": len(news_items)}

    except Exception as e:
        logger.error(f"[API] Error fetching trending news: {str(e)}")
        raise HTTPException(status_code=500, detail=f"Failed to fetch trending news: {str(e)}")


@router.post("/scout/analyze")
async def analyze_stock_live(request: ScoutAnalyzeRequest):
    """Analyze any stock with real-time data and news.

    Returns stock metrics, company news, CEO news, and market analysis.
    """
    logger.info(f"[API] POST /scout/analyze - ticker={request.ticker}")

    try:
        scout = ScoutAgent()
        trending = TrendingAgent()

        # Get stock data (async, with timeout)
        logger.info(f"Fetching stock data for {request.ticker}")
        stock_data = await scout.check_stock_impact(request.ticker)

        if not stock_data:
            logger.warning(f"No stock data returned for {request.ticker}")
            stock_data = {
                "ticker": request.ticker,
                "current_price": 0,
                "drop_percent": 0,
                "z_score": 0,
                "is_crashing": False,
                "error": "Market closed or invalid ticker",
            }

        if not stock_data.get("current_price"):
            try:
                us_ticker = "AAPL"
                us_stock = await scout.check_stock_impact(us_ticker)
                if us_stock and us_stock.get("current_price"):
                    stock_data = {
                        "ticker": request.ticker,
                        "current_price": us_stock.get("current_price"),
                        "drop_percent": us_stock.get("drop_percent", 0),
                        "z_score": us_stock.get("z_score", 0),
                        "is_crashing": us_stock.get("is_crashing", False),
                        "fallback_ticker": us_ticker,
                    }
            except Exception:
                pass

        # Get company name from ticker
        if ".NS" in request.ticker:
            company_name = request.ticker.replace(".NS", "")
        elif ".BO" in request.ticker:
            company_name = request.ticker.replace(".BO", "")
        else:
            company_name = request.ticker

        logger.info(f"[DEBUG] Ticker: {request.ticker} -> Company: {company_name}")

        # Fetch news - use scan mode for general news (tolerate missing LLM key on Scout)
        logger.info(f"Fetching general news for {company_name}")
        try:
            company_news_result = await trending.scan_async(company_name, {})
        except LLMError:
            company_news_result = {
                "sources": {"news": trending.fetch_news(company_name)}
            }
        logger.info(f"[DEBUG] Trending Agent returned: {company_news_result}")

        ceo_news = []
        analysis_news = []

        company_articles = []
        source_news = company_news_result.get("sources", {}).get("news", [])
        if source_news:
            logger.info(f"[DEBUG] Found {len(source_news)} articles")
            for article in source_news[:5]:
                logger.info(f"[DEBUG] Article: {article.get('title', 'No title')}")
                company_articles.append({
                    'title': article.get('title', 'No title'),
                    'source': article.get('source', 'Unknown'),
                    'time': article.get('published', 'Recent'),
                })
        else:
            logger.warning("[DEBUG] No articles found in scan result")

        logger.info(f"[DEBUG] Extracted {len(company_articles)} articles for response")

        result = {
            "stock": stock_data,
            "news": {
                "company": company_articles,
                "ceo": ceo_news,
                "analysis": analysis_news,
            },
            "ticker": request.ticker,
            "analyzed_at": datetime.now().isoformat(),
        }

        logger.info(f"[API] Scout analysis complete for {request.ticker}")
        return result

    except MarketDataUnavailable as e:
        logger.error(f"[API] Market data unavailable: {e}")
        raise HTTPException(
            status_code=503,
            detail={
                "error": "Market data unavailable",
                "code": "market_data_unavailable",
                "message": str(e),
            },
        )
    except Exception as e:
        logger.error(f"[API] Error in scout analysis: {str(e)}")
        raise HTTPException(status_code=500, detail=f"Analysis failed: {str(e)}")


@router.post("/personal/scan")
async def personal_watch_scan(request: PersonalScanRequest):
    """Trigger a Personal Watch scan for a VIP."""
    logger.info(f"[API] POST /personal/scan - VIP: {request.name}")

    # Fail safely if LLM is not configured and we are not in demo mode
    settings = get_settings()
    if not settings.has_llm and not settings.DEMO_MODE:
        raise HTTPException(
            status_code=503,
            detail={
                "error": "LLM API is not configured. Set LLM_API_KEY or enable DEMO_MODE.",
                "code": "llm_not_configured",
            },
        )

    try:
        vip_profile = {
            "name": request.name,
            "official_handles": request.official_handles or {},
            "phone_number": request.phone_number,
        }

        results = await process_personal_watch_async(vip_profile)

        logger.info(
            f"[API] Scan complete: {results.get('total_mentions', 0)} mentions, "
            f"{results.get('high_risk_count', 0)} high-risk"
        )
        settings = get_settings()
        if settings.DEMO_MODE and not settings.has_llm:
            results["demo"] = True
        return results

    except LLMError:
        raise
    except Exception as e:
        logger.error(f"[API] Personal Watch scan failed: {str(e)}")
        raise HTTPException(status_code=500, detail=f"Scan failed: {str(e)}")


@router.post("/defense/generate")
async def generate_defense_endpoint(request: DefenseRequest):
    """Generate a PR defense statement using the configured LLM."""
    logger.info(f"[API] POST /defense/generate")

    # Fail safely if LLM is not configured and we are not in demo mode
    settings = get_settings()
    if not settings.has_llm and not settings.DEMO_MODE:
        raise HTTPException(
            status_code=503,
            detail={
                "error": "LLM API is not configured. Set LLM_API_KEY or enable DEMO_MODE.",
                "code": "llm_not_configured",
            },
        )

    try:
        statement = await generate_defense_async(request.rumor_text)
        resp = {"defense_statement": statement}
        settings = get_settings()
        if settings.DEMO_MODE and not settings.has_llm:
            resp["demo"] = True
        return resp
    except LLMError:
        raise
    except Exception as e:
        logger.error(f"[API] Defense generation failed: {e}")
        raise HTTPException(status_code=500, detail=f"Defense generation failed: {str(e)}")
