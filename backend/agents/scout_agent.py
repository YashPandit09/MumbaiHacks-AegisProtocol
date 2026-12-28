"""
Scout Agent: Predictive Financial Engine
==========================================
Detects statistical anomalies in stock prices and predicts future crashes
using volatility analysis and linear regression forecasting.

Market data is sourced from yfinance (free, no API key required).
"""

import asyncio
import logging
import re
from datetime import datetime, timezone
from typing import Dict, List, Optional

import numpy as np
import yfinance as yf

from backend.config import get_settings
from backend.log_redaction import truncate_for_log


# Configure logging
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)


# Ticker validation: allow symbols like AAPL, TATAMOTORS.NS, ^GSPC, etc.
TICKER_RE = re.compile(r"^[A-Z0-9.\-^=]{1,15}$")

# Simple in-memory cache: ticker -> (timestamp, result)
_market_cache: Dict[str, tuple] = {}
CACHE_TTL_SECONDS = 60

# Company name cache: ticker -> (timestamp, company_name); 1 hour TTL
_company_cache: Dict[str, tuple] = {}
_COMPANY_CACHE_TTL_SECONDS = 3600


class MarketDataUnavailable(Exception):
    """Raised when market data cannot be fetched for a ticker."""


class TickerNotFound(Exception):
    """Raised when a real ticker has no yfinance market data.

    The API router maps this to HTTP 404 {"code": "ticker_not_found"}.
    """


def _validate_ticker(ticker: str) -> None:
    if not TICKER_RE.match(ticker or ""):
        raise TickerNotFound(f"Invalid ticker symbol: {truncate_for_log(ticker)!r}")


def _get_from_cache(ticker: str) -> Optional[Dict]:
    entry = _market_cache.get(ticker)
    if not entry:
        return None
    ts, data = entry
    if (datetime.now() - ts).total_seconds() > CACHE_TTL_SECONDS:
        return None
    return data


def _put_in_cache(ticker: str, data: Dict) -> None:
    _market_cache[ticker] = (datetime.now(), data)


async def _get_company_name_cached(ticker: str) -> Optional[str]:
    """Resolve the company name for a ticker from yfinance info.

    Results are cached for 1 hour. Falls back to the ticker stem
    (e.g. ``AAPL`` from ``AAPL``, ``TATAMOTORS`` from ``TATAMOTORS.NS``)
    when yfinance has no name or the lookup fails. The lookup runs on a
    thread with a short timeout so it never blocks the event loop.
    """
    entry = _company_cache.get(ticker)
    if entry:
        ts, name = entry
        if (datetime.now() - ts).total_seconds() < _COMPANY_CACHE_TTL_SECONDS:
            return name

    def _lookup() -> str:
        try:
            tk = yf.Ticker(ticker)
            info = tk.info or {}
            name = info.get("shortName") or info.get("longName") or ""
            if name:
                return name
        except Exception:
            pass
        # Fallback to the ticker stem
        stem = ticker.split(".")[0]
        return stem

    try:
        name = await asyncio.wait_for(asyncio.to_thread(_lookup), timeout=5.0)
    except asyncio.TimeoutError:
        name = ticker.split(".")[0]
    except Exception:
        name = ticker.split(".")[0]

    _company_cache[ticker] = (datetime.now(), name)
    return name


def _fetch_stock_data_sync(ticker: str) -> Dict:
    """Synchronous yfinance fetch (runs in a thread via asyncio.to_thread)."""
    _validate_ticker(ticker)

    cached = _get_from_cache(ticker)
    if cached is not None:
        return cached

    try:
        tk = yf.Ticker(ticker)
        # 1-minute intraday for the last day
        hist = tk.history(period="1d", interval="1m")
        if hist.empty or len(hist) < 10:
            # Fallback to daily closes
            hist = tk.history(period="5d", interval="1d")
        if hist.empty:
            raise MarketDataUnavailable(f"No price data for {ticker}")

        closes = [float(p) for p in hist["Close"].dropna().tolist()]
        if len(closes) < 2:
            raise MarketDataUnavailable(f"Insufficient price points for {ticker}")

        result = {
            "ticker": ticker,
            "closes": closes,
            "latest_price": closes[-1],
            "fetched_at": datetime.now().isoformat(),
        }
        _put_in_cache(ticker, result)
        return result
    except TickerNotFound:
        raise
    except Exception as exc:
        raise MarketDataUnavailable(f"yfinance fetch failed for {ticker}: {exc}")


async def fetch_stock_data(ticker: str) -> Dict:
    """Async wrapper around the synchronous yfinance fetch."""
    return await asyncio.to_thread(_fetch_stock_data_sync, ticker)


def extract_prices(stock_data: Dict) -> List[float]:
    """Extract closing prices from cached stock data."""
    return list(stock_data.get("closes", []))


def analyze_volatility(prices: List[float]) -> Dict:
    """
    Analyze price volatility using statistical methods.

    Calculates the Z-score of the latest price to detect anomalies.
    A Z-score below -2.0 indicates the price is 2 standard deviations
    below the mean, flagged as a "Sigma Event" (potential crash).
    """
    try:
        prices_array = np.array(prices)

        mean_price = float(np.mean(prices_array))
        std_dev = float(np.std(prices_array))
        latest_price = float(prices_array[-1])

        if std_dev > 0:
            z_score = (latest_price - mean_price) / std_dev
        else:
            z_score = 0.0

        if z_score < -2.0:
            status = "SIGMA_EVENT"
            logger.warning(f"⚠️ CRASH DETECTED: Z-score = {z_score:.2f}")
        elif z_score < -1.0:
            status = "HIGH_VOLATILITY"
        elif z_score > 2.0:
            status = "RALLY"
        else:
            status = "STABLE"

        return {
            "mean": round(mean_price, 2),
            "std_dev": round(std_dev, 2),
            "z_score": round(z_score, 2),
            "volatility_status": status,
            "latest_price": round(latest_price, 2),
        }

    except Exception as e:
        logger.error(f"Error in volatility analysis: {str(e)}")
        return {
            "z_score": 0.0,
            "volatility_status": "ERROR",
            "error": str(e),
        }


def predict_impact(prices: List[float]) -> Dict:
    """
    Predict future price movement using linear regression.

    Uses the last 10 price points to calculate a trend line, then
    extrapolates 12 data points (60 minutes) into the future.
    """
    try:
        recent_prices = prices[-10:]
        prices_array = np.array(recent_prices)

        x = np.arange(len(recent_prices))
        coefficients = np.polyfit(x, prices_array, 1)
        slope = float(coefficients[0])
        intercept = float(coefficients[1])

        future_time_index = len(recent_prices) + 12
        projected_price = slope * future_time_index + intercept

        current_price = float(prices_array[-1])
        estimated_change = ((projected_price - current_price) / current_price) * 100

        if slope < -0.1:
            trend = "DOWNWARD"
        elif slope > 0.1:
            trend = "UPWARD"
        else:
            trend = "SIDEWAYS"

        # Ensure projected_loss sign is consistent with the trend direction:
        # a downward projection must show a negative change, an upward
        # projection a positive change.
        if trend == "DOWNWARD" and estimated_change > 0:
            estimated_change = -abs(estimated_change)
        elif trend == "UPWARD" and estimated_change < 0:
            estimated_change = abs(estimated_change)

        logger.info(f"Prediction: {trend} trend, projected change: {estimated_change:.2f}%")

        return {
            "projected_price_1hr": round(projected_price, 2),
            "projected_loss": round(estimated_change, 2),
            "trend": trend,
            "slope": round(slope, 4),
            "confidence": "MEDIUM",
        }

    except Exception as e:
        logger.error(f"Error in impact prediction: {str(e)}")
        return {
            "projected_price_1hr": 0.0,
            "projected_loss": 0.0,
            "trend": "UNKNOWN",
            "error": str(e),
        }


def _synthetic_prices(crash: bool = True) -> List[float]:
    """Build a deterministic synthetic price series.

    Starts near 100 and gently drifts. When ``crash`` is True the final
    price plunges below the mean by more than 2 standard deviations so
    volatility analysis flags a SIGMA_EVENT.
    """
    base = [100.0 + i * 0.25 for i in range(20)]  # 100.0 .. 104.75
    if crash:
        base.append(90.0)  # sudden crash below the mean
    else:
        base.append(105.0)
    return base


class ScoutAgent:
    """
    The Scout Agent monitors stock prices for anomalies and predicts future movements.

    Key Features:
    - Statistical anomaly detection using Z-score analysis
    - Volatility monitoring with 2-sigma threshold
    - Linear regression-based price prediction
    - Real-time market data integration via yfinance (no API key)
    - Deterministic synthetic (demo) mode for DEMO.NS or DEMO_MODE=true
    """

    def __init__(self):
        """Initialize the Scout Agent."""
        logger.info("Scout Agent initialized with yfinance")

    async def process_task(self, task: Dict) -> Dict:
        """
        Main processing method for the Scout Agent.

        Orchestrates the entire analysis pipeline:
        1. Resolve the ticker (demo vs real).
        2. Fetch stock data (real or synthetic).
        3. Extract closing prices.
        4. Analyze volatility for crash detection.
        5. Predict future price movement.

        Args:
            task: Task dictionary containing ticker and other parameters

        Returns:
            Dict containing complete analysis results
        """
        try:
            ticker = task.get("ticker", "TATAMOTORS.NS")
            settings = get_settings()
            demo_mode = bool(settings.DEMO_MODE)
            is_demo_ticker = (ticker or "").upper() == "DEMO.NS"
            use_demo = demo_mode or is_demo_ticker

            logger.info("🔍 Processing Scout task for ticker: %s", truncate_for_log(ticker))

            if use_demo:
                # Deterministic synthetic demo payload
                prices = _synthetic_prices(crash=True)
                volatility = analyze_volatility(prices)
                prediction = predict_impact(prices)
                current_price = prices[-1]
                return {
                    "ticker": ticker,
                    "current_price": round(current_price, 2),
                    "timestamp": datetime.now(timezone.utc).isoformat(),
                    "stats": {
                        "z_score": volatility.get("z_score", 0.0),
                        "volatility_status": volatility.get("volatility_status", "SIGMA_EVENT"),
                        "mean": volatility.get("mean", 0.0),
                        "std_dev": volatility.get("std_dev", 0.0),
                    },
                    "prediction": {
                        "projected_price_1hr": prediction.get("projected_price_1hr", 0.0),
                        "projected_loss": prediction.get("projected_loss", 0.0),
                        "trend": prediction.get("trend", "DOWNWARD"),
                    },
                    "status": "completed",
                    "data_points_analyzed": len(prices),
                    "demo": True,
                    "source": "synthetic",
                    "market_data_available": False,
                }

            # Step 1: Fetch stock data (real)
            stock_data = await fetch_stock_data(ticker)

            # Step 2: Extract prices
            prices = extract_prices(stock_data)
            if not prices:
                raise TickerNotFound(f"No price data for {ticker}")

            # Step 3: Analyze volatility
            volatility_analysis = analyze_volatility(prices)
            current_price = volatility_analysis.get("latest_price", prices[-1])

            # Step 4: Predict impact
            prediction = predict_impact(prices)

            # Step 5: Compile results
            result = {
                "ticker": ticker,
                "current_price": current_price,
                "timestamp": datetime.now(timezone.utc).isoformat(),
                "stats": {
                    "z_score": volatility_analysis.get("z_score", 0.0),
                    "volatility_status": volatility_analysis.get("volatility_status", "UNKNOWN"),
                    "mean": volatility_analysis.get("mean", 0.0),
                    "std_dev": volatility_analysis.get("std_dev", 0.0),
                },
                "prediction": {
                    "projected_price_1hr": prediction.get("projected_price_1hr", 0.0),
                    "projected_loss": prediction.get("projected_loss", 0.0),
                    "trend": prediction.get("trend", "UNKNOWN"),
                },
                "status": "completed",
                "data_points_analyzed": len(prices),
                "demo": False,
                "source": "yfinance",
                "market_data_available": True,
            }

            if volatility_analysis.get("volatility_status") == "SIGMA_EVENT":
                logger.critical(f"🚨 SIGMA EVENT DETECTED for {ticker}!")
                logger.critical(
                    f"   Current: {current_price} | Z-score: {volatility_analysis.get('z_score')}"
                )
                logger.critical(
                    f"   Projected 1hr: {prediction.get('projected_price_1hr')} ({prediction.get('projected_loss')}%)"
                )

            return result

        except TickerNotFound as e:
            logger.warning(
                "Ticker not found for %s: %s",
                truncate_for_log(task.get("ticker", "UNKNOWN")),
                e,
            )
            raise
        except MarketDataUnavailable as e:
            logger.error(f"Market data unavailable for {task.get('ticker', 'UNKNOWN')}: {e}")
            raise
        except Exception as e:
            logger.error(f"Error processing Scout task: {str(e)}")
            raise MarketDataUnavailable(
                f"Scout processing failed for {task.get('ticker', 'UNKNOWN')}: {e}"
            )

    async def check_stock_impact(self, ticker: str) -> Dict:
        """Check if a stock is crashing (drop >= 2% or Z-score <= -2)."""
        settings = get_settings()
        demo_mode = bool(settings.DEMO_MODE)
        is_demo_ticker = (ticker or "").upper() == "DEMO.NS"
        if demo_mode or is_demo_ticker:
            prices = _synthetic_prices(crash=True)
            vol = analyze_volatility(prices)
            z = float(vol.get("z_score", 0.0))
            last = float(prices[-1])
            first = float(prices[0])
            drop_percent = ((last - first) / first) * 100.0
            is_crashing = (drop_percent <= -2.0) or (z <= -2.0)
            return {
                "ticker": ticker,
                "current_price": round(last, 2),
                "drop_percent": round(drop_percent, 2),
                "z_score": round(z, 2),
                "is_crashing": bool(is_crashing),
                "timestamp": datetime.now(timezone.utc).isoformat(),
                "demo": True,
                "source": "synthetic",
                "market_data_available": False,
            }
        try:
            stock_data = await fetch_stock_data(ticker)
            prices = extract_prices(stock_data)
            if not prices or len(prices) < 2:
                return {}
            first = float(prices[0])
            last = float(prices[-1])
            if first == 0:
                return {}
            drop_percent = ((last - first) / first) * 100.0
            vol = analyze_volatility(prices)
            z = float(vol.get("z_score", 0.0))
            is_crashing = (drop_percent <= -2.0) or (z <= -2.0)
            return {
                "ticker": ticker,
                "current_price": round(last, 2),
                "drop_percent": round(drop_percent, 2),
                "z_score": round(z, 2),
                "is_crashing": bool(is_crashing),
                "timestamp": datetime.now(timezone.utc).isoformat(),
                "demo": False,
                "source": "yfinance",
                "market_data_available": True,
            }
        except TickerNotFound:
            return {}
        except MarketDataUnavailable:
            return {}
        except Exception as e:
            logger.error(f"check_stock_impact error: {e}")
            return {}


from functools import lru_cache


@lru_cache(maxsize=1)
def get_scout_agent() -> ScoutAgent:
    """Lazily construct and cache the ScoutAgent singleton."""
    return ScoutAgent()


def process_scout_task(task: Dict) -> Dict:
    """
    External interface for processing Scout tasks.

    Args:
        task: Task dictionary with ticker and parameters

    Returns:
        Analysis results dictionary
    """
    try:
        return asyncio.run(get_scout_agent().process_task(task))
    except TickerNotFound as e:
        return {
            "ticker": task.get("ticker", "UNKNOWN"),
            "status": "failed",
            "error": str(e),
            "error_code": "ticker_not_found",
        }
    except MarketDataUnavailable as e:
        return {
            "ticker": task.get("ticker", "UNKNOWN"),
            "status": "failed",
            "error": str(e),
            "error_code": "market_data_unavailable",
        }
    except Exception as e:
        return {
            "ticker": task.get("ticker", "UNKNOWN"),
            "status": "failed",
            "error": str(e),
        }


if __name__ == "__main__":
    import asyncio

    async def main():
        result = await get_scout_agent().process_task(
            {"ticker": "TATAMOTORS.NS", "type": "volatility_check"}
        )
        logger.info("\n" + "=" * 60)
        logger.info("SCOUT AGENT TEST RESULTS")
        logger.info("=" * 60)
        import json

        logger.info(json.dumps(result, indent=2))

    asyncio.run(main())
