from __future__ import annotations

from tradingagents.recommender.performance_tracker.benchmark_calculator import (
    BenchmarkCalculator,
    default_benchmark_for_market,
)
from tradingagents.recommender.performance_tracker.price_loader import MappingPriceLoader
from tradingagents.recommender.performance_tracker.schemas import PricePoint


def test_default_benchmark_for_market():
    assert default_benchmark_for_market("us_equity") == "SPY"
    assert default_benchmark_for_market("a_share") == "000300.SH"
    assert default_benchmark_for_market("crypto") == "BTC"


def test_benchmark_calculator_returns_horizon_returns():
    loader = MappingPriceLoader(
        {
            "SPY": [
                PricePoint(date=f"2026-06-{18 + index:02d}", close=100 + index)
                for index in range(22)
            ]
        }
    )
    symbol, returns = BenchmarkCalculator(loader).calculate(market="us_equity", trade_date="2026-06-18")

    assert symbol == "SPY"
    assert round(returns[1], 6) == 0.01
    assert round(returns[20], 6) == 0.2
