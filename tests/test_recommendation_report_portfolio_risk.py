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
                "base_risk_budget": 0.60,
                "sector_cap": 0.30,
                "total_position_before": 0.50,
                "total_position_after": 0.42,
                "cash_position": 0.58,
                "sector_exposure_after_caps": {"Tech": 0.30, "Healthcare": 0.12},
                "apm": {
                    "ic_proxy": 0.06,
                    "breadth_proxy": 4.0,
                    "transfer_coefficient": 0.80,
                    "expected_information_ratio": 0.096,
                    "active_risk_budget": 0.45,
                },
                "hrp": {"target_weights": {"AAA": 0.08, "BBB": 0.06}},
                "black_litterman": {"target_weights": {"AAA": 0.07, "BBB": 0.05}},
                "systematic_trading": {
                    "volatility_target": 0.16,
                    "estimated_portfolio_volatility_after_targeting": 0.12,
                    "max_single_position": 0.10,
                },
                "risk_contributions": {"AAA": 0.60, "BBB": 0.40},
                "methodology": [
                    "Active Portfolio Management: 用 IC、广度和传导系数估算主动风险预算。",
                    "Hierarchical Risk Parity: 用行业/主题聚类和逆波动分配风险。",
                    "Black-Litterman lite: 用 HRP 作为先验融合观点。",
                ],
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
    assert "APM主动管理" in markdown
    assert "HRP目标权重" in markdown
    assert "Black-Litterman融合权重" in markdown
    assert "风险贡献" in markdown
    assert "组合风控调整" in markdown
