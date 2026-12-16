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
from datetime import datetime
from typing import Dict, List, Optional

import numpy as np
import yfinance as yf

from backend.config import get_settings

settings = get_settings()

# Configure logging
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

# Ticker validation: allow symbols like AAPL, TATAMOTORS.NS, ^GSPC, etc.
TICKER_RE = re.compile(r"^[A-Z0-9.\-^=]{1,15}$")

# Simple in-memory cache: ticker -> (timestamp, result)
_market_cache: Dict[str, tuple] = {}
CACHE_TTL_SECONDS = 60


class MarketDataUnavailable(Exception):
    """Raised when market data cannot be fetched for a ticker."""


def _validate_ticker(ticker: str) -> None:
    if not TICKER_RE.match(ticker or ""):
        raise MarketDataUnavailable(f"Invalid ticker symbol: {ticker!r}")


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
    except MarketDataUnavailable:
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


class ScoutAgent:
    """
    The Scout Agent monitors stock prices for anomalies and predicts future movements.

    Key Features:
    - Statistical anomaly detection using Z-score analysis
    - Volatility monitoring with 2-sigma threshold
    - Linear regression-based price prediction
    - Real-time market data integration via yfinance (no API key)
    """

    def __init__(self):
        """Initialize the Scout Agent."""
        logger.info("Scout Agent initialized with yfinance")

    async def process_task(self, task: Dict) -> Dict:
        """
        Main processing method for the Scout Agent.

        Orchestrates the entire analysis pipeline:
        1. Fetch real-time stock data
        2. Extract closing prices
        3. Analyze volatility for crash detection
        4. Predict future price movement

        Args:
            task: Task dictionary containing ticker and other parameters

        Returns:
            Dict containing complete analysis results
        """
        try:
            ticker = task.get("ticker", "TATAMOTORS.NS")
            logger.info(f"🔍 Processing Scout task for ticker: {ticker}")

            # DEMO MODE: Return mock crash for DEMO.NS ticker
            if ticker == "DEMO.NS":
                logger.critical("🎬 DEMO MODE: Simulating Sigma Event for demonstration")
                return {
                    "ticker": "DEMO.NS",
                    "current_price": 1250.00,
                    "timestamp": datetime.now().isoformat(),
                    "stats": {
                        "z_score": -2.8,
                        "volatility_status": "SIGMA_EVENT",
                        "mean": 1300.00,
                        "std_dev": 17.86,
                    },
                    "prediction": {
                        "projected_price_1hr": 1200.00,
                        "projected_loss": -4.0,
                        "trend": "DOWNWARD",
                    },
                    "status": "completed",
                    "data_points_analyzed": 100,
                    "demo_mode": True,
                }

            # Step 1: Fetch stock data
            stock_data = await fetch_stock_data(ticker)

            # Step 2: Extract prices
            prices = extract_prices(stock_data)
            if not prices:
                return {
                    "ticker": ticker,
                    "status": "failed",
                    "error": "Failed to extract price data",
                }

            # Step 3: Analyze volatility
            volatility_analysis = analyze_volatility(prices)
            current_price = volatility_analysis.get("latest_price", prices[-1])

            # Step 4: Predict impact
            prediction = predict_impact(prices)

            # Step 5: Compile results
            result = {
                "ticker": ticker,
                "current_price": current_price,
                "timestamp": datetime.now().isoformat(),
                "stats": {
                    "z_score": volatility_analysis.get("z_score", 0.0),
                    "volatility_status": volatility_analysis.get(
                        "volatility_status", "UNKNOWN"
                    ),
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

        except MarketDataUnavailable as e:
            logger.error(f"Market data unavailable for {ticker}: {e}")
            return {
                "ticker": task.get("ticker", "UNKNOWN"),
                "status": "failed",
                "error": str(e),
                "error_code": "market_data_unavailable",
            }
        except Exception as e:
            logger.error(f"Error processing Scout task: {str(e)}")
            return {
                "ticker": task.get("ticker", "UNKNOWN"),
                "status": "failed",
                "error": str(e),
            }

    async def check_stock_impact(self, ticker: str) -> Dict:
        """Check if a stock is crashing (drop >= 2% or Z-score <= -2)."""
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
                "timestamp": datetime.now().isoformat(),
            }
        except MarketDataUnavailable:
            return {}
        except Exception as e:
            logger.error(f"check_stock_impact error: {e}")
            return {}


# Agent instance for external use
scout_agent = ScoutAgent()


def process_scout_task(task: Dict) -> Dict:
    """
    External interface for processing Scout tasks.

    Args:
        task: Task dictionary with ticker and parameters

    Returns:
        Analysis results dictionary
    """
    try:
        return asyncio.run(scout_agent.process_task(task))
    except Exception as e:
        return {
            "ticker": task.get("ticker", "UNKNOWN"),
            "status": "failed",
            "error": str(e),
        }


if __name__ == "__main__":
    import asyncio

    async def main():
        result = await scout_agent.process_task(
            {"ticker": "TATAMOTORS.NS", "type": "volatility_check"}
        )
        print("\n" + "=" * 60)
        print("SCOUT AGENT TEST RESULTS")
        print("=" * 60)
        import json

        print(json.dumps(result, indent=2))

    asyncio.run(main())
