"""Hermetic tests for ScoutAgent with mocked yfinance."""

import asyncio
import sys
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest
from fastapi.testclient import TestClient

from backend.config import Settings
from backend.agents.scout_agent import (
    ScoutAgent,
    MarketDataUnavailable,
    TickerNotFound,
    _validate_ticker,
    analyze_volatility,
    predict_impact,
    extract_prices,
    fetch_stock_data,
    _get_company_name_cached,
    _synthetic_prices,
)


class TestTickerValidation:
    def test_valid_tickers(self):
        for t in ["AAPL", "TATAMOTORS.NS", "^GSPC", "BRK-A", "MSFT=", "XYZ123"]:
            _validate_ticker(t)  # should not raise

    def test_invalid_tickers(self):
        for t in ["", "a" * 16, "invalid ticker", "A@B", "lowers"]:
            with pytest.raises(TickerNotFound):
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
    async def test_demo_mode_returns_demo_source_synthetic(self):
        """C1: DEMO.NS carries demo=true and source=synthetic."""
        agent = ScoutAgent()
        result = await agent.process_task({"ticker": "DEMO.NS"})
        assert result["status"] == "completed"
        assert result["demo"] is True
        assert result["source"] == "synthetic"
        assert result["market_data_available"] is False
        assert result["stats"]["volatility_status"] == "SIGMA_EVENT"

    @pytest.mark.asyncio
    async def test_demo_mode_for_any_ticker(self):
        """C1: Any ticker when DEMO_MODE=true returns synthetic demo payload."""
        import backend.agents.scout_agent as sa

        orig = sa.get_settings
        sa.get_settings = lambda: Settings(_env_file=None, DEMO_MODE=True)
        try:
            agent = ScoutAgent()
            result = await agent.process_task({"ticker": "AAPL"})
            assert result["status"] == "completed"
            assert result["demo"] is True
            assert result["source"] == "synthetic"
            assert result["market_data_available"] is False
            assert result["stats"]["volatility_status"] == "SIGMA_EVENT"
        finally:
            sa.get_settings = orig

    @pytest.mark.asyncio
    async def test_unknown_ticker_raises_ticker_not_found(self):
        """C2: A real ticker with no yfinance data raises TickerNotFound."""
        agent = ScoutAgent()
        with patch(
            "backend.agents.scout_agent.fetch_stock_data",
            side_effect=TickerNotFound("no data"),
        ):
            with pytest.raises(TickerNotFound):
                await agent.process_task({"ticker": "INVALID.XYZ"})

    @pytest.mark.asyncio
    async def test_yahoo_failure_raises_market_data_unavailable(self):
        """C2: Yahoo/network failure raises MarketDataUnavailable (-> 503)."""
        agent = ScoutAgent()
        with patch(
            "backend.agents.scout_agent.fetch_stock_data",
            side_effect=MarketDataUnavailable("network down"),
        ):
            with pytest.raises(MarketDataUnavailable):
                await agent.process_task({"ticker": "AAPL"})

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
    async def test_check_stock_impact_demo(self):
        agent = ScoutAgent()
        result = await agent.check_stock_impact("DEMO.NS")
        assert result["demo"] is True
        assert result["source"] == "synthetic"
        assert result["market_data_available"] is False
        assert result["is_crashing"] is True

    @pytest.mark.asyncio
    async def test_real_ticker_format_rejected(self):
        agent = ScoutAgent()
        # Lowercase ticker should raise TickerNotFound
        with pytest.raises(TickerNotFound):
            await agent.process_task({"ticker": "aapl"})


class TestCompanyNameResolution:
    @pytest.mark.asyncio
    async def test_company_name_resolution_and_fallback(self):
        """C3: Resolve company name from yfinance info; fallback to stem."""
        import backend.agents.scout_agent as sa

        sa._company_cache.clear()

        class _FakeTicker:
            def __init__(self, symbol):
                self.symbol = symbol

            @property
            def info(self):
                if self.symbol == "AAPL":
                    return {"shortName": "Apple Inc."}
                if self.symbol == "MSFT":
                    return {"longName": "Microsoft Corporation"}
                return {}

        with patch("backend.agents.scout_agent.yf.Ticker", _FakeTicker):
            name_aapl = await sa._get_company_name_cached("AAPL")
            assert name_aapl == "Apple Inc."

            name_msft = await sa._get_company_name_cached("MSFT")
            assert name_msft == "Microsoft Corporation"

            # Unknown ticker falls back to stem
            sa._company_cache.clear()
            name_unknown = await sa._get_company_name_cached("ZZZZ.ZZ")
            assert name_unknown == "ZZZZ"


def test_synthetic_prices_crash():
    """The synthetic demo series always crashes (SIGMA_EVENT)."""
    prices = _synthetic_prices(crash=True)
    assert len(prices) == 21
    result = analyze_volatility(prices)
    assert result["volatility_status"] == "SIGMA_EVENT"

    prices_ok = _synthetic_prices(crash=False)
    result_ok = analyze_volatility(prices_ok)
    assert result_ok["volatility_status"] != "SIGMA_EVENT"


def test_fetch_stock_data_mocked(monkeypatch):
    """fetch_stock_data returns the cached fetch result."""
    async def run():
        with patch(
            "backend.agents.scout_agent._fetch_stock_data_sync",
            return_value={"closes": [1.0, 2.0, 3.0], "latest_price": 3.0},
        ):
            data = await fetch_stock_data("AAPL")
            assert data["closes"] == [1.0, 2.0, 3.0]

    asyncio.run(run())


# ---------------------------------------------------------------------------
# Router-level tests: TickerNotFound -> 404, MarketDataUnavailable -> 503
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_scout_router_ticker_not_found_404(monkeypatch):
    """C2: Unknown ticker -> HTTP 404 {"code": "ticker_not_found"}."""
    from main import app
    from backend.routers import agents as agents_router
    from backend.config import get_settings

    monkeypatch.setattr(
        agents_router,
        "get_settings",
        lambda: Settings(LLM_API_KEY="gsk_testkey1234567890"),
    )
    get_settings.cache_clear()

    async def raise_ticker_not_found(self, task):
        raise TickerNotFound("no price data")

    monkeypatch.setattr(
        "backend.agents.scout_agent.ScoutAgent.process_task",
        raise_ticker_not_found,
    )
    client = TestClient(app)
    resp = client.post("/api/scout/analyze", json={"ticker": "ZZZZ.ZZ"})
    assert resp.status_code == 404
    assert resp.json()["detail"]["code"] == "ticker_not_found"


@pytest.mark.asyncio
async def test_scout_router_market_data_unavailable_503(monkeypatch):
    """C2: Yahoo/network failure -> HTTP 503 {"code": "market_data_unavailable"}."""
    from main import app
    from backend.routers import agents as agents_router
    from backend.config import get_settings

    monkeypatch.setattr(
        agents_router,
        "get_settings",
        lambda: Settings(LLM_API_KEY="gsk_testkey1234567890"),
    )
    get_settings.cache_clear()

    async def raise_market_data_unavailable(self, task):
        raise MarketDataUnavailable("network down")

    monkeypatch.setattr(
        "backend.agents.scout_agent.ScoutAgent.process_task",
        raise_market_data_unavailable,
    )
    client = TestClient(app)
    resp = client.post("/api/scout/analyze", json={"ticker": "AAPL"})
    assert resp.status_code == 503
    assert resp.json()["detail"]["code"] == "market_data_unavailable"
