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
from typing import Dict, List, Optional
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from backend.auth import require_admin
from backend.config import get_settings
from backend.log_redaction import truncate_for_log
from backend.agents.scout_agent import (
    ScoutAgent,
    MarketDataUnavailable,
    TickerNotFound,
    _get_company_name_cached,
)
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


class ScoutStats(BaseModel):
    """Volatility statistics for a scout analysis."""

    z_score: float
    volatility_status: str
    mean: float
    std_dev: float


class ScoutPrediction(BaseModel):
    """Price prediction for a scout analysis."""

    projected_price_1hr: float
    projected_loss: float
    trend: str
    slope: Optional[float] = None


class ScoutArticle(BaseModel):
    """A single news article in a scout analysis."""

    title: str
    source: str
    time: str


class ScoutAnalyzeResponse(BaseModel):
    """Response model for POST /api/scout/analyze.

    Explicit contract so the frontend, verify_all, and OpenAPI all read
    the same keys: ticker, company_name, current_price,
    market_data_available, stats, prediction, articles, demo, source, status.
    """

    ticker: str
    company_name: Optional[str] = None
    current_price: Optional[float] = None
    market_data_available: bool = False
    stats: ScoutStats
    prediction: ScoutPrediction
    articles: List[ScoutArticle] = Field(default_factory=list)
    demo: bool = False
    source: str = "unknown"
    status: str = "completed"
    analyzed_at: str


class DefenseRequest(BaseModel):
    """Request body for generating a defense statement."""

    rumor_text: str


class PersonalScanRequest(BaseModel):
    """Request model for Personal Watch scan."""

    name: str
    official_handles: Optional[Dict[str, str]] = None
    phone_number: Optional[str] = None


_APIFY_IDENTIFIER_KEYS = ("instagram_url", "instagram", "hashtag")


def _requests_apify(identifiers: Optional[Dict]) -> bool:
    return bool(identifiers and any(identifiers.get(k) for k in _APIFY_IDENTIFIER_KEYS))


@router.post("/trending/scan")
async def trending_scan(request: TrendingScanRequest, http_request: Request):
    """Trigger the Bollywood Trending Agent ingestion pass.

    Public for news/box-office scans (rate-limited). Passing Apify-backed
    identifiers (instagram_url, instagram, hashtag) requires admin auth.
    """
    logger.info(f"[API] POST /trending/scan - asset={request.asset_name}")

    if _requests_apify(request.identifiers):
        await require_admin(http_request)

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
        unique_articles = {article["title"]: article for article in all_articles}.values()

        # Sort by publication time (newest first) and take top 4
        sorted_articles = sorted(
            unique_articles,
            key=lambda x: x.get("published", ""),
            reverse=True,
        )[:4]

        # Format for frontend
        news_items = []
        for article in sorted_articles:
            news_items.append(
                {
                    "title": article.get("title", "No title"),
                    "link": article.get("link", "#"),
                    "time": article.get("age_minutes", 0),
                    "source": "Market News",
                }
            )

        logger.info(f"[API] Returning {len(news_items)} trending news articles")
        return {"items": news_items, "count": len(news_items)}

    except Exception as e:
        logger.error(f"[API] Error fetching trending news: {str(e)}")
        raise HTTPException(status_code=500, detail=f"Failed to fetch trending news: {str(e)}")


@router.post(
    "/scout/analyze",
    response_model=ScoutAnalyzeResponse,
)
async def analyze_stock_live(request: ScoutAnalyzeRequest):
    """Analyze any stock with real-time data and news.

    Returns stock metrics, company news, CEO news, and market analysis.
    """
    logger.info("[API] POST /scout/analyze - ticker=%s", truncate_for_log(request.ticker))

    settings = get_settings()
    demo_mode = bool(settings.DEMO_MODE)
    is_demo_ticker = (request.ticker or "").upper() == "DEMO.NS"
    use_demo = demo_mode or is_demo_ticker

    try:
        scout = ScoutAgent()
        trending = TrendingAgent()

        # Get stock data via process_task (raises TickerNotFound /
        # MarketDataUnavailable which we map to HTTP errors below).
        # For DEMO.NS or DEMO_MODE, process_task returns synthetic data
        # with NO network calls.
        logger.info("Fetching stock data for %s", truncate_for_log(request.ticker))
        stock_data = await scout.process_task({"ticker": request.ticker})

        # Company name: for demo mode / DEMO.NS, skip yfinance lookup entirely
        # (no network calls). Otherwise resolve from yfinance with stem fallback.
        if use_demo:
            company_name = request.ticker.split(".")[0]
            logger.info(f"Ticker: {request.ticker} -> Company: {company_name} (demo, no lookup)")
        else:
            company_name = await _get_company_name_cached(request.ticker)
            logger.info(f"Ticker: {request.ticker} -> Company: {company_name}")

        # Fetch news - use the company name as the query. Only do this for
        # non-demo mode; in demo mode we skip news to avoid any network calls.
        company_articles: List[dict] = []
        if not use_demo:
            logger.info(f"Fetching general news for {company_name}")
            try:
                company_news_result = await trending.scan_async(company_name, {})
            except LLMError:
                company_news_result = {"sources": {"news": trending.fetch_news(company_name)}}
            logger.debug("Trending Agent returned news for %s", company_name)

            source_news = company_news_result.get("sources", {}).get("news", [])
            if source_news:
                logger.info(f"Found {len(source_news)} articles for {company_name}")
                for article in source_news[:5]:
                    company_articles.append(
                        {
                            "title": article.get("title", "No title"),
                            "source": article.get("source", "Unknown"),
                            "time": article.get("published", "Recent"),
                        }
                    )
            else:
                logger.warning("No articles found in scan result for %s", company_name)
        else:
            logger.info("Demo mode: skipping news fetch for %s", request.ticker)

        # Build the explicit response per ScoutAnalyzeResponse contract
        result = ScoutAnalyzeResponse(
            ticker=request.ticker,
            company_name=company_name,
            current_price=stock_data.get("current_price"),
            market_data_available=stock_data.get("market_data_available", False),
            stats=ScoutStats(
                z_score=stock_data.get("stats", {}).get("z_score", 0.0),
                volatility_status=stock_data.get("stats", {}).get("volatility_status", "UNKNOWN"),
                mean=stock_data.get("stats", {}).get("mean", 0.0),
                std_dev=stock_data.get("stats", {}).get("std_dev", 0.0),
            ),
            prediction=ScoutPrediction(
                projected_price_1hr=stock_data.get("prediction", {}).get(
                    "projected_price_1hr", 0.0
                ),
                projected_loss=stock_data.get("prediction", {}).get("projected_loss", 0.0),
                trend=stock_data.get("prediction", {}).get("trend", "UNKNOWN"),
                slope=stock_data.get("prediction", {}).get("slope"),
            ),
            articles=company_articles,
            demo=stock_data.get("demo", False),
            source=stock_data.get("source", "unknown"),
            status=stock_data.get("status", "completed"),
            analyzed_at=datetime.now(timezone.utc).isoformat(),
        )

        logger.info(f"[API] Scout analysis complete for {request.ticker}")
        return result

    except TickerNotFound as e:
        logger.warning("[API] Ticker not found: %s — %s", truncate_for_log(request.ticker), e)
        raise HTTPException(
            status_code=404,
            detail={
                "error": f"Ticker not found: {request.ticker}",
                "code": "ticker_not_found",
            },
        )
    except MarketDataUnavailable as e:
        logger.error(f"[API] Market data unavailable: {request.ticker} — {e}")
        raise HTTPException(
            status_code=503,
            detail={
                "error": "Market data unavailable",
                "code": "market_data_unavailable",
                "message": str(e),
            },
        )
    except LLMError:
        raise
    except Exception as e:
        logger.error(f"[API] Error in scout analysis: {str(e)}")
        raise HTTPException(status_code=500, detail=f"Analysis failed: {str(e)}")


@router.post("/personal/scan", dependencies=[Depends(require_admin)])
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
    logger.info("[API] POST /defense/generate")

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
