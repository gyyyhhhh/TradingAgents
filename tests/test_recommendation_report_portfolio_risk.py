from __future__ import annotations

from tradingagents.recommender.recommendation_pipeline import render_recommendation_markdown


def test_recommendation_markdown_includes_portfolio_risk_details():
    markdown = render_recommendation_markdown(
        {
            "market": "us",
            "horizon": "swing",
            "risk_level": "balanced",
            "candidate_analysis_depth": "quick",
            "research_plan": {"selected_agents": [], "skipped_agents": {}},
            "sector_report": {"market_regime": "neutral"},
            "capital_flow_report": {},
            "backtest_report": {},
            "portfolio_risk": {
                "risk_level": "balanced",
                "market_regime": "neutral",
                "risk_budget": 0.45,
                "sector_cap": 0.30,
                "total_position_before": 0.50,
                "total_position_after": 0.42,
                "cash_position": 0.58,
                "sector_exposure_after_caps": {"Tech": 0.30, "Healthcare": 0.12},
                "notes": ["组合总仓位超过风险预算，已压缩"],
            },
            "recommendations": [
                {
                    "rank": 1,
                    "symbol": "AAA",
                    "action": "观察",
                    "position": "6.0%",
                    "confidence": 0.55,
                    "final_score": 66,
                    "valid_until": "2026-07-01",
                    "reference_price": 100,
                    "entry_price_range": "98 - 102",
                    "stop_loss_price": "94",
                    "validity_window": "测试",
                    "entry_plan": "测试",
                    "stop_loss": "测试",
                    "take_profit": "测试",
                    "decision_adjustments": {
                        "portfolio_risk_control": {
                            "risk_budget": 0.45,
                            "position_before": 0.08,
                            "position_after": 0.06,
                        }
                    },
                }
            ],
            "screened_candidates": [],
            "deep_results": [],
        }
    )

    assert "## 组合风控" in markdown
    assert "行业预算" in markdown
    assert "行业暴露" in markdown
    assert "组合风控调整" in markdown
