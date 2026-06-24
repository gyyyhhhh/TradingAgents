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
