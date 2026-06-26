from __future__ import annotations

from tradingagents.recommender.performance_tracker.outcome_calculator import OutcomeCalculator
from tradingagents.recommender.performance_tracker.price_loader import MappingPriceLoader
from tradingagents.recommender.performance_tracker.schemas import (
    PricePoint,
    RecommendationSnapshot,
    RecommendationSymbolSnapshot,
)


def _prices(symbol_start: float) -> list[PricePoint]:
    return [
        PricePoint(date=f"2026-06-{18 + index:02d}", close=symbol_start + index, high=symbol_start + index + 1, low=symbol_start + index - 1)
        for index in range(22)
    ]


def test_outcome_calculator_computes_returns_and_excess():
    snapshot = RecommendationSnapshot(
        run_id="run-1",
        trade_date="2026-06-18",
        market="us_equity",
        symbols=[
            RecommendationSymbolSnapshot(
                symbol="NVDA",
                action="BUY",
                rank=1,
                final_score=88,
                entry_price=100,
                stop_loss=95,
                take_profit=112,
                sector="semiconductor",
            )
        ],
    )
    loader = MappingPriceLoader({"NVDA": _prices(100), "SPY": _prices(100)})

    benchmark, outcomes = OutcomeCalculator(loader).evaluate_snapshot(snapshot)

    assert benchmark == "SPY"
    assert len(outcomes) == 1
    assert round(outcomes[0].return_5d, 6) == 0.05
    assert round(outcomes[0].excess_return_20d, 6) == 0.0
    assert outcomes[0].take_profit_hit is True
    assert outcomes[0].stop_loss_hit is False


def test_outcome_calculator_marks_missing_price_data():
    snapshot = RecommendationSnapshot(
        run_id="run-1",
        trade_date="2026-06-18",
        market="us_equity",
        symbols=[RecommendationSymbolSnapshot(symbol="NVDA", action="BUY")],
    )
    loader = MappingPriceLoader({"SPY": _prices(100)})

    _, outcomes = OutcomeCalculator(loader).evaluate_snapshot(snapshot)

    assert outcomes[0].missing_price_data is True
    assert "no price data" in outcomes[0].missing_reason
