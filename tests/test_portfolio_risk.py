from __future__ import annotations

from tradingagents.recommender.portfolio_risk import apply_portfolio_risk_controls
from tradingagents.recommender.schemas import Recommendation


def _rec(symbol: str, position: str = "10.0%", action: str = "买入", sector: str = "unknown") -> Recommendation:
    return Recommendation(
        rank=1,
        symbol=symbol,
        action=action,
        position=position,
        confidence=0.8,
        final_score=82,
        time_horizon="swing",
        validity_window="短线信号",
        valid_until="2026-07-01",
        reference_price=100.0,
        entry_price_range="98.00 - 102.00",
        stop_loss_price="94.00",
        entry_plan="测试",
        stop_loss="测试",
        take_profit="测试",
        core_reasons=["测试"],
        main_risks=[],
        invalid_conditions=[],
        decision_adjustments={
            "candidate_context": {
                "sector": sector,
            }
        },
    )


def _pct(value: str) -> float:
    return float(value.rstrip("%")) / 100.0


def _with_metrics(
    recommendation: Recommendation,
    *,
    volatility: float,
    ret_20d: float = 0.04,
    ret_60d: float = 0.08,
    max_drawdown: float = -0.12,
    factor_score: float = 72,
    capital_flow_score: float = 68,
) -> Recommendation:
    context = recommendation.decision_adjustments.setdefault("candidate_context", {})
    context.update(
        {
            "volatility": volatility,
            "ret_20d": ret_20d,
            "ret_60d": ret_60d,
            "max_drawdown": max_drawdown,
            "factor_score": factor_score,
            "capital_flow_score": capital_flow_score,
        }
    )
    return recommendation


def test_portfolio_risk_scales_total_position_to_budget():
    recommendations = [_rec("AAA"), _rec("BBB"), _rec("CCC")]

    summary = apply_portfolio_risk_controls(
        recommendations,
        risk_level="conservative",
        market_regime="risk_off",
        backtest_report={"valid": True, "pbo_proxy": 0.0, "walk_forward_stability": 1.0},
    )

    total_after = sum(_pct(item.position) for item in recommendations)
    assert total_after <= summary["risk_budget"] + 0.001
    assert summary["scale"] < 1
    assert summary["scaled_symbols"] == ["AAA", "BBB", "CCC"]
    assert all("portfolio_risk_control" in item.decision_adjustments for item in recommendations)
    assert all(
        "position_final" in item.decision_adjustments["portfolio_risk_control"]
        for item in recommendations
    )


def test_portfolio_risk_records_afml_gate_and_blocks_avoids():
    recommendations = [_rec("AAA"), _rec("BBB", action="回避")]

    summary = apply_portfolio_risk_controls(
        recommendations,
        risk_level="balanced",
        market_regime="neutral",
        backtest_report={
            "valid": True,
            "pbo_proxy": 0.72,
            "deflated_sharpe_proxy": -0.2,
            "walk_forward_stability": 0.3,
            "sample_quality": "thin_sample",
        },
    )

    assert summary["afml_gate"]["active"]
    assert "AAA" in summary["gated_symbols"]
    assert "BBB" in summary["blocked_symbols"]
    assert recommendations[1].position == "0.0%"


def test_portfolio_risk_caps_sector_concentration():
    recommendations = [
        _rec("AAA", position="15.0%", sector="Tech"),
        _rec("BBB", position="15.0%", sector="Tech"),
        _rec("CCC", position="5.0%", sector="Healthcare"),
    ]

    summary = apply_portfolio_risk_controls(
        recommendations,
        risk_level="conservative",
        market_regime="risk_on",
        backtest_report={"valid": True, "pbo_proxy": 0.0, "walk_forward_stability": 1.0},
    )

    assert summary["sector_exposure_after_caps"]["Tech"] <= summary["sector_cap"] + 0.001
    assert set(summary["sector_scaled_symbols"]) == {"AAA", "BBB"}


def test_portfolio_risk_caps_unknown_sector_concentration():
    recommendations = [
        _rec("AAA", position="15.0%"),
        _rec("BBB", position="15.0%"),
    ]

    summary = apply_portfolio_risk_controls(
        recommendations,
        risk_level="conservative",
        market_regime="risk_on",
        backtest_report={"valid": True, "pbo_proxy": 0.0, "walk_forward_stability": 1.0},
    )

    assert summary["sector_exposure_after_caps"]["unknown"] <= summary["sector_cap"] + 0.001
    assert set(summary["sector_scaled_symbols"]) == {"AAA", "BBB"}


def test_portfolio_risk_exports_apm_hrp_bl_and_systematic_controls():
    recommendations = [
        _with_metrics(_rec("AAA", position="8.0%", sector="Tech"), volatility=0.24),
        _with_metrics(_rec("BBB", position="7.0%", sector="Healthcare"), volatility=0.18, ret_20d=0.02),
        _with_metrics(_rec("CCC", position="6.0%", sector="Industrials"), volatility=0.32, ret_60d=0.03),
    ]

    summary = apply_portfolio_risk_controls(
        recommendations,
        risk_level="balanced",
        market_regime="risk_on",
        backtest_report={
            "valid": True,
            "score": 72,
            "pbo_proxy": 0.18,
            "deflated_sharpe_proxy": 0.45,
            "walk_forward_stability": 0.82,
            "sample_size": 8,
            "effective_trials": 12,
            "sample_quality": "ok",
        },
    )

    assert summary["apm"]["framework"] == "Active Portfolio Management"
    assert summary["apm"]["expected_information_ratio"] > 0
    assert summary["hrp"]["enabled"]
    assert summary["hrp"]["target_weights"]
    assert summary["black_litterman"]["enabled"]
    assert summary["black_litterman"]["target_weights"]
    assert summary["systematic_trading"]["framework"] == "Systematic Trading risk controls"
    assert summary["risk_contributions"]
    assert "Active Portfolio Management" in " ".join(summary["methodology"])
    for item in recommendations:
        control = item.decision_adjustments["portfolio_risk_control"]
        assert "apm_active_return_view" in control
        assert "hrp_target_weight" in control
        assert "black_litterman_target_weight" in control
        assert "systematic_cap" in control
        assert "risk_contribution" in control


def test_systematic_layer_compresses_high_volatility_single_name_risk():
    recommendations = [
        _with_metrics(
            _rec("HOT", position="14.0%", sector="Tech"),
            volatility=0.70,
            max_drawdown=-0.35,
            ret_20d=0.12,
            ret_60d=0.18,
        ),
        _with_metrics(_rec("BAL", position="5.0%", sector="Healthcare"), volatility=0.18),
    ]

    summary = apply_portfolio_risk_controls(
        recommendations,
        risk_level="balanced",
        market_regime="risk_on",
        backtest_report={
            "valid": True,
            "pbo_proxy": 0.10,
            "deflated_sharpe_proxy": 0.60,
            "walk_forward_stability": 0.85,
            "sample_size": 10,
            "effective_trials": 14,
            "sample_quality": "ok",
        },
    )

    hot_control = recommendations[0].decision_adjustments["portfolio_risk_control"]
    assert _pct(recommendations[0].position) <= hot_control["systematic_cap"] + 0.001
    assert "HOT" in summary["model_scaled_symbols"]
