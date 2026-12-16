"""Hermetic tests for ScoutAgent with mocked yfinance."""

import asyncio
import sys
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest

from backend.agents.scout_agent import (
    ScoutAgent,
    MarketDataUnavailable,
    _validate_ticker,
    analyze_volatility,
    predict_impact,
    extract_prices,
    fetch_stock_data,
)


class TestTickerValidation:
    def test_valid_tickers(self):
        for t in ["AAPL", "TATAMOTORS.NS", "^GSPC", "BRK-A", "MSFT=", "XYZ123"]:
            _validate_ticker(t)  # should not raise

    def test_invalid_tickers(self):
        for t in ["", "a" * 16, "invalid ticker", "A@B", "lowers"]:
            with pytest.raises(MarketDataUnavailable):
                _validate_ticker(t)


class TestVolatilityAnalysis:
    def test_sigma_event(self):
        # Prices trending down sharply
        prices = [100.0, 99.0, 98.0, 97.0, 96.0, 95.0, 94.0, 93.0, 92.0, 50.0]
        result = analyze_volatility(prices)
        assert result["volatility_status"] == "SIGMA_EVENT"
        assert result["z_score"] < -2.0

    def test_stable(self):
        prices = [100.0] * 20
        result = analyze_volatility(prices)
        assert result["volatility_status"] == "STABLE"
        assert result["z_score"] == 0.0


class TestPredictImpact:
    def test_downward_trend(self):
        prices = [100.0, 99.0, 98.0, 97.0, 96.0, 95.0, 94.0, 93.0, 92.0, 91.0]
        result = predict_impact(prices)
        assert result["trend"] == "DOWNWARD"
        assert result["projected_loss"] < 0


class TestExtractPrices:
    def test_extract_prices(self):
        data = {"closes": [100.0, 101.0, 102.0]}
        prices = extract_prices(data)
        assert prices == [100.0, 101.0, 102.0]


class TestScoutAgentAsync:
    @pytest.mark.asyncio
    async def test_demo_mode(self):
        agent = ScoutAgent()
        result = await agent.process_task({"ticker": "DEMO.NS"})
        assert result["status"] == "completed"
        assert result["demo_mode"] is True
        assert result["stats"]["volatility_status"] == "SIGMA_EVENT"

    @pytest.mark.asyncio
    async def test_market_data_unavailable(self):
        agent = ScoutAgent()
        with patch(
            "backend.agents.scout_agent.fetch_stock_data",
            side_effect=MarketDataUnavailable("no data"),
        ):
            result = await agent.process_task({"ticker": "INVALID.XYZ"})
            assert result["status"] == "failed"
            assert result.get("error_code") == "market_data_unavailable"

    @pytest.mark.asyncio
    async def test_check_stock_impact_empty(self):
        agent = ScoutAgent()
        with patch(
            "backend.agents.scout_agent.fetch_stock_data",
            return_value={"closes": []},
        ):
            result = await agent.check_stock_impact("AAPL")
            assert result == {}

    @pytest.mark.asyncio
    async def test_real_ticker_format_rejected(self):
        agent = ScoutAgent()
        # Lowercase ticker should fail validation
        result = await agent.process_task({"ticker": "aapl"})
        assert result["status"] == "failed"
