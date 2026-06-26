from __future__ import annotations

from tradingagents.recommender.performance_tracker.schemas import (
    PerformanceSummary,
    RecommendationOutcome,
    RecommendationSnapshot,
    RecommendationSymbolSnapshot,
)


def test_recommendation_snapshot_schema_accepts_mvp_fields():
    snapshot = RecommendationSnapshot(
        run_id="run-1",
        trade_date="2026-06-18",
        market="us_equity",
        universe="sp500",
        model_version="stable-20260626-portfolio-risk-v1",
        symbols=[
            RecommendationSymbolSnapshot(
                symbol="NVDA",
                action="BUY",
                rank=1,
                final_score=88.5,
                confidence=0.82,
                recommended_position=0.08,
                entry_price=125.0,
                stop_loss=118.0,
                take_profit=140.0,
                sector="semiconductor",
            )
        ],
    )

    assert snapshot.symbols[0].symbol == "NVDA"
    assert snapshot.symbols[0].recommended_position == 0.08


def test_performance_summary_schema_keeps_outcomes():
    outcome = RecommendationOutcome(
        symbol="NVDA",
        trade_date="2026-06-18",
        action="BUY",
        return_20d=0.1,
        excess_return_20d=0.05,
    )
    summary = PerformanceSummary(
        run_id="run-1",
        trade_date="2026-06-18",
        market="us_equity",
        benchmark_symbol="SPY",
        total_recommendations=1,
        evaluated_recommendations=1,
        missing_price_data=0,
        outcomes=[outcome],
    )

    assert summary.outcomes[0].excess_return_20d == 0.05
