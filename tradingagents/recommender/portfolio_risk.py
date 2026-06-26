from __future__ import annotations

import re
import math
from typing import Any

from .decision_gates import build_backtest_gate
from .schemas import Recommendation


_BASE_RISK_BUDGETS = {
    "conservative": 0.35,
    "balanced": 0.60,
    "aggressive": 0.80,
}

_MARKET_REGIME_MULTIPLIERS = {
    "risk_off": 0.55,
    "neutral": 0.75,
    "risk_on": 1.00,
}

_SECTOR_CAPS = {
    "conservative": 0.20,
    "balanced": 0.30,
    "aggressive": 0.40,
}

_SINGLE_POSITION_CAPS = {
    "conservative": 0.08,
    "balanced": 0.10,
    "aggressive": 0.14,
}

_VOLATILITY_TARGETS = {
    "conservative": 0.12,
    "balanced": 0.16,
    "aggressive": 0.22,
}

_DEFAULT_VOLATILITY = 0.28


def _position_value(position: str) -> float:
    match = re.search(r"-?\d+(?:\.\d+)?", str(position or ""))
    if not match:
        return 0.0
    value = float(match.group(0))
    return value / 100.0 if value > 1 else value


def _format_position(value: float) -> str:
    return f"{max(0.0, min(1.0, value)):.1%}"


def _clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, value))


def _safe_float(value: Any, default: float = 0.0) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return default
    return number if math.isfinite(number) else default


def _candidate_context(item: Recommendation) -> dict[str, Any]:
    adjustments = item.decision_adjustments or {}
    return dict(adjustments.get("candidate_context") or {})


def _sector_of(item: Recommendation) -> str:
    context = _candidate_context(item)
    return str(context.get("sector") or "unknown")


def _estimated_volatility(item: Recommendation) -> float:
    volatility = _safe_float(_candidate_context(item).get("volatility"), _DEFAULT_VOLATILITY)
    if volatility <= 0:
        volatility = _DEFAULT_VOLATILITY
    return _clamp(volatility, 0.08, 0.90)


def _candidate_metric(item: Recommendation, key: str, default: float = 0.0) -> float:
    return _safe_float(_candidate_context(item).get(key), default)


def _portfolio_budget(risk_level: str, market_regime: str, gate: dict[str, Any]) -> float:
    base = _BASE_RISK_BUDGETS.get(str(risk_level or "balanced"), _BASE_RISK_BUDGETS["balanced"])
    regime_multiplier = _MARKET_REGIME_MULTIPLIERS.get(str(market_regime or "neutral"), 0.75)
    gate_multiplier = float(gate.get("position_multiplier") or 1.0)
    if gate.get("force_observe"):
        gate_multiplier = min(gate_multiplier, 0.65)
    if gate.get("force_avoid"):
        gate_multiplier = min(gate_multiplier, 0.30)
    return round(max(0.0, min(0.90, base * regime_multiplier * gate_multiplier)), 4)


def _active_recommendations(recommendations: list[Recommendation]) -> list[Recommendation]:
    return [item for item in recommendations if item.action != "回避" and _position_value(item.position) > 0]


def _ic_proxy(backtest_report: dict[str, Any]) -> float:
    """Translate validation quality into an APM-style skill proxy.

    This is deliberately conservative: it treats AFML diagnostics as a haircut
    on skill instead of as proof of edge.
    """
    pbo = _safe_float(backtest_report.get("pbo_proxy"), 0.50)
    stability = _safe_float(backtest_report.get("walk_forward_stability"), 0.35)
    deflated_sharpe = _safe_float(backtest_report.get("deflated_sharpe_proxy"), 0.0)
    sample_quality = str(backtest_report.get("sample_quality") or "")
    quality_penalty = 0.02 if "thin" in sample_quality else 0.0
    skill = 0.02 + stability * 0.07 + max(deflated_sharpe, 0.0) * 0.025 - pbo * 0.055 - quality_penalty
    if not backtest_report.get("valid", True):
        skill *= 0.55
    return round(_clamp(skill, 0.0, 0.16), 4)


def _breadth_proxy(recommendations: list[Recommendation], backtest_report: dict[str, Any]) -> float:
    active = _active_recommendations(recommendations)
    if not active:
        return 0.0
    unique_sectors = len({_sector_of(item) for item in active})
    structural_breadth = unique_sectors + max(0, len(active) - unique_sectors) * 0.45
    sample_size = _safe_float(backtest_report.get("sample_size"), len(active))
    effective_trials = _safe_float(backtest_report.get("effective_trials"), max(len(active), 1))
    return round(max(1.0, min(structural_breadth, sample_size, effective_trials)), 4)


def _transfer_coefficient(recommendations: list[Recommendation], gate: dict[str, Any]) -> float:
    active = _active_recommendations(recommendations)
    total = sum(_position_value(item.position) for item in active)
    if total <= 0:
        return 0.0
    sector_exposures: dict[str, float] = {}
    for item in active:
        sector = _sector_of(item)
        sector_exposures[sector] = sector_exposures.get(sector, 0.0) + _position_value(item.position)
    max_sector_share = max(sector_exposures.values(), default=0.0) / total
    pbo = _safe_float((gate or {}).get("pbo_proxy"), 0.0)
    constraint_drag = max(0.0, max_sector_share - 0.35) * 0.65
    gate_drag = pbo * 0.18
    if gate.get("force_observe"):
        gate_drag += 0.08
    if gate.get("force_avoid"):
        gate_drag += 0.15
    return round(_clamp(0.92 - constraint_drag - gate_drag, 0.35, 0.95), 4)


def _build_apm_profile(
    recommendations: list[Recommendation],
    backtest_report: dict[str, Any],
    gate: dict[str, Any],
    base_budget: float,
) -> dict[str, Any]:
    ic = _ic_proxy(backtest_report)
    breadth = _breadth_proxy(recommendations, backtest_report)
    transfer = _transfer_coefficient(recommendations, gate)
    expected_ir = ic * math.sqrt(max(breadth, 0.0)) * transfer
    budget_multiplier = _clamp(0.72 + expected_ir, 0.55, 1.0)
    active_risk_budget = round(base_budget * budget_multiplier, 4)
    return {
        "framework": "Active Portfolio Management",
        "ic_proxy": round(ic, 4),
        "breadth_proxy": round(breadth, 4),
        "transfer_coefficient": round(transfer, 4),
        "expected_information_ratio": round(expected_ir, 4),
        "base_risk_budget": round(base_budget, 4),
        "budget_multiplier": round(budget_multiplier, 4),
        "active_risk_budget": active_risk_budget,
        "notes": [
            "以信息系数、独立决策广度和约束传导系数估算组合层可承受主动风险。",
            "该指标只作为仓位预算折扣，不把回测或模型分数解释为确定收益。",
        ],
    }


def _momentum_sign(item: Recommendation) -> int:
    ret_20d = _candidate_metric(item, "ret_20d")
    ret_60d = _candidate_metric(item, "ret_60d")
    combined = 0.6 * ret_20d + 0.4 * ret_60d
    if combined > 0.01:
        return 1
    if combined < -0.01:
        return -1
    return 0


def _proxy_correlation_matrix(items: list[Recommendation]) -> dict[str, dict[str, float]]:
    matrix: dict[str, dict[str, float]] = {}
    for left in items:
        row: dict[str, float] = {}
        for right in items:
            if left.symbol == right.symbol:
                corr = 1.0
            else:
                corr = 0.72 if _sector_of(left) == _sector_of(right) else 0.28
                left_sign = _momentum_sign(left)
                right_sign = _momentum_sign(right)
                if left_sign and right_sign:
                    corr += 0.06 if left_sign == right_sign else -0.05
                vol_gap = abs(_estimated_volatility(left) - _estimated_volatility(right))
                corr -= min(0.08, vol_gap * 0.08)
            row[right.symbol] = round(_clamp(corr, 0.05, 1.0), 4)
        matrix[left.symbol] = row
    return matrix


def _portfolio_variance(
    weights: dict[str, float],
    volatilities: dict[str, float],
    correlations: dict[str, dict[str, float]],
) -> float:
    variance = 0.0
    symbols = list(weights)
    for left in symbols:
        for right in symbols:
            variance += (
                weights.get(left, 0.0)
                * weights.get(right, 0.0)
                * volatilities.get(left, _DEFAULT_VOLATILITY)
                * volatilities.get(right, _DEFAULT_VOLATILITY)
                * correlations.get(left, {}).get(right, 0.30)
            )
    return max(0.0, variance)


def _hrp_targets(
    recommendations: list[Recommendation],
    budget: float,
) -> dict[str, Any]:
    active = _active_recommendations(recommendations)
    if not active or budget <= 0:
        return {
            "enabled": False,
            "target_weights": {},
            "cluster_budgets": {},
            "proxy_correlation_matrix": {},
        }
    correlations = _proxy_correlation_matrix(active)
    sectors: dict[str, list[Recommendation]] = {}
    for item in active:
        sectors.setdefault(_sector_of(item), []).append(item)

    cluster_inverse_risk: dict[str, float] = {}
    for sector, items in sectors.items():
        equal_weight = 1.0 / max(len(items), 1)
        weights = {item.symbol: equal_weight for item in items}
        volatilities = {item.symbol: _estimated_volatility(item) for item in items}
        cluster_inverse_risk[sector] = 1.0 / max(_portfolio_variance(weights, volatilities, correlations), 1e-6)

    inverse_total = sum(cluster_inverse_risk.values()) or 1.0
    cluster_budgets = {
        sector: budget * value / inverse_total for sector, value in cluster_inverse_risk.items()
    }
    target_weights: dict[str, float] = {}
    for sector, items in sectors.items():
        inverse_vol = {item.symbol: 1.0 / max(_estimated_volatility(item), 0.05) for item in items}
        inverse_vol_total = sum(inverse_vol.values()) or 1.0
        for item in items:
            target_weights[item.symbol] = cluster_budgets[sector] * inverse_vol[item.symbol] / inverse_vol_total

    return {
        "enabled": True,
        "framework": "Hierarchical Risk Parity proxy",
        "target_weights": {symbol: round(value, 4) for symbol, value in target_weights.items()},
        "cluster_budgets": {sector: round(value, 4) for sector, value in cluster_budgets.items()},
        "proxy_correlation_matrix": correlations,
        "notes": [
            "先按行业/主题近似聚类，再在簇内按逆波动分配，避免单一行业或同向资产吃掉风险预算。",
        ],
    }


def _active_return_view(item: Recommendation) -> float:
    context = _candidate_context(item)
    score_edge = _clamp((float(item.final_score or 0.0) - 50.0) / 50.0, -1.0, 1.0)
    confidence = _clamp(float(item.confidence or 0.0), 0.20, 0.95)
    factor_edge = (_safe_float(context.get("factor_score"), 50.0) - 50.0) / 100.0
    flow_edge = (_safe_float(context.get("capital_flow_score"), 50.0) - 50.0) / 100.0
    momentum = _clamp(0.6 * _safe_float(context.get("ret_20d")) + 0.4 * _safe_float(context.get("ret_60d")), -0.25, 0.25)
    view = score_edge * 0.08 + factor_edge * 0.04 + flow_edge * 0.035 + momentum * 0.30
    return round(view * confidence, 4)


def _black_litterman_targets(
    recommendations: list[Recommendation],
    hrp_targets: dict[str, Any],
    budget: float,
    gate: dict[str, Any],
) -> dict[str, Any]:
    active = _active_recommendations(recommendations)
    if not active or budget <= 0:
        return {"enabled": False, "target_weights": {}, "views": {}}
    priors = dict(hrp_targets.get("target_weights") or {})
    if not priors:
        equal = budget / max(len(active), 1)
        priors = {item.symbol: equal for item in active}

    views = {item.symbol: _active_return_view(item) for item in active}
    view_scores = {
        item.symbol: max(0.0, views[item.symbol]) * _clamp(item.confidence, 0.2, 0.95) / max(_estimated_volatility(item), 0.05)
        for item in active
    }
    view_total = sum(view_scores.values())
    if view_total <= 0:
        view_weights = {item.symbol: priors.get(item.symbol, 0.0) / max(sum(priors.values()), 1e-9) for item in active}
    else:
        view_weights = {symbol: value / view_total for symbol, value in view_scores.items()}

    avg_confidence = sum(_clamp(item.confidence, 0.2, 0.95) for item in active) / len(active)
    gate_multiplier = _safe_float(gate.get("position_multiplier"), 1.0)
    view_blend = _clamp(0.20 + avg_confidence * 0.35, 0.20, 0.55) * _clamp(gate_multiplier, 0.35, 1.0)
    prior_total = sum(priors.values()) or 1.0
    target_weights: dict[str, float] = {}
    for item in active:
        prior_share = priors.get(item.symbol, 0.0) / prior_total
        posterior_share = (1.0 - view_blend) * prior_share + view_blend * view_weights.get(item.symbol, 0.0)
        target_weights[item.symbol] = budget * posterior_share

    return {
        "enabled": True,
        "framework": "Black-Litterman lite",
        "prior_weights": {symbol: round(value, 4) for symbol, value in priors.items()},
        "views": {symbol: round(value, 4) for symbol, value in views.items()},
        "view_blend": round(view_blend, 4),
        "target_weights": {symbol: round(value, 4) for symbol, value in target_weights.items()},
        "notes": [
            "用 HRP 权重作为先验，用团队评分/因子/资金流/动量形成观点，只在置信度足够时温和偏离先验。",
        ],
    }


def _risk_contributions(
    recommendations: list[Recommendation],
    correlations: dict[str, dict[str, float]],
) -> dict[str, float]:
    active = _active_recommendations(recommendations)
    weights = {item.symbol: _position_value(item.position) for item in active}
    volatilities = {item.symbol: _estimated_volatility(item) for item in active}
    variance = _portfolio_variance(weights, volatilities, correlations)
    if variance <= 1e-12:
        return {item.symbol: 0.0 for item in active}
    contributions: dict[str, float] = {}
    for item in active:
        symbol = item.symbol
        marginal = 0.0
        for other in active:
            other_symbol = other.symbol
            marginal += (
                weights.get(other_symbol, 0.0)
                * volatilities.get(symbol, _DEFAULT_VOLATILITY)
                * volatilities.get(other_symbol, _DEFAULT_VOLATILITY)
                * correlations.get(symbol, {}).get(other_symbol, 0.30)
            )
        contributions[symbol] = weights.get(symbol, 0.0) * marginal / variance
    return {symbol: round(value, 4) for symbol, value in contributions.items()}


def _systematic_caps(
    recommendations: list[Recommendation],
    *,
    risk_level: str,
    budget: float,
) -> dict[str, Any]:
    max_single = _SINGLE_POSITION_CAPS.get(str(risk_level or "balanced"), _SINGLE_POSITION_CAPS["balanced"])
    volatility_target = _VOLATILITY_TARGETS.get(str(risk_level or "balanced"), _VOLATILITY_TARGETS["balanced"])
    single_name_caps: dict[str, float] = {}
    notes: list[str] = []
    for item in _active_recommendations(recommendations):
        cap = min(max_single, budget)
        volatility = _estimated_volatility(item)
        max_drawdown = _candidate_metric(item, "max_drawdown")
        if volatility >= 0.55:
            cap *= 0.70
            notes.append(f"{item.symbol} 波动率偏高，系统交易层降低单票上限")
        if max_drawdown <= -0.28:
            cap *= 0.75
            notes.append(f"{item.symbol} 历史回撤偏深，系统交易层降低单票上限")
        single_name_caps[item.symbol] = round(max(0.0, cap), 4)
    return {
        "framework": "Systematic Trading risk controls",
        "volatility_target": volatility_target,
        "max_single_position": max_single,
        "single_name_caps": single_name_caps,
        "notes": notes
            or [
                "使用波动目标、单票上限和回撤保护约束仓位，宁可多留现金也不放大不可验证风险。",
            ],
    }


def _apply_model_caps(
    recommendations: list[Recommendation],
    *,
    risk_level: str,
    budget: float,
    backtest_report: dict[str, Any],
    gate: dict[str, Any],
) -> dict[str, Any]:
    hrp = _hrp_targets(recommendations, budget)
    bl = _black_litterman_targets(recommendations, hrp, budget, gate)
    systematic = _systematic_caps(recommendations, risk_level=risk_level, budget=budget)
    correlations = dict(hrp.get("proxy_correlation_matrix") or _proxy_correlation_matrix(_active_recommendations(recommendations)))
    target_weights = dict(bl.get("target_weights") or hrp.get("target_weights") or {})
    single_caps = dict(systematic.get("single_name_caps") or {})

    model_scaled_symbols: list[str] = []
    for item in recommendations:
        current = _position_value(item.position)
        if current <= 0:
            continue
        target = _safe_float(target_weights.get(item.symbol), 0.0)
        systematic_cap = _safe_float(single_caps.get(item.symbol), budget)
        model_cap = min(systematic_cap, max(target * 1.35, min(0.015, systematic_cap)))
        if current > model_cap >= 0:
            item.position = _format_position(model_cap)
            model_scaled_symbols.append(item.symbol)
            item.main_risks.append("APM/HRP/Black-Litterman/Systematic Trading 组合模型触发，仓位已按目标风险压缩")

    active = _active_recommendations(recommendations)
    weights = {item.symbol: _position_value(item.position) for item in active}
    volatilities = {item.symbol: _estimated_volatility(item) for item in active}
    variance = _portfolio_variance(weights, volatilities, correlations)
    estimated_volatility = math.sqrt(variance) if variance > 0 else 0.0
    volatility_target = _safe_float(systematic.get("volatility_target"), 0.16)
    volatility_scale = 1.0
    if estimated_volatility > volatility_target and estimated_volatility > 0:
        volatility_scale = volatility_target / estimated_volatility
        for item in active:
            old = _position_value(item.position)
            item.position = _format_position(old * volatility_scale)
            if item.symbol not in model_scaled_symbols:
                model_scaled_symbols.append(item.symbol)
            item.main_risks.append("组合年化波动估计超过目标，系统交易层按波动目标压缩仓位")

    risk_contrib = _risk_contributions(recommendations, correlations)
    for item in recommendations:
        adjustments = dict(item.decision_adjustments or {})
        control = dict(adjustments.get("portfolio_risk_control") or {})
        control.update(
            {
                "apm_active_return_view": _active_return_view(item),
                "estimated_volatility": round(_estimated_volatility(item), 4),
                "hrp_target_weight": round(_safe_float((hrp.get("target_weights") or {}).get(item.symbol)), 4),
                "black_litterman_target_weight": round(_safe_float(target_weights.get(item.symbol)), 4),
                "systematic_cap": round(_safe_float(single_caps.get(item.symbol)), 4),
                "position_after_model_cap": round(_position_value(item.position), 4),
                "risk_contribution": round(_safe_float(risk_contrib.get(item.symbol)), 4),
                "position_final": round(_position_value(item.position), 4),
            }
        )
        adjustments["portfolio_risk_control"] = control
        item.decision_adjustments = adjustments

    weights_after = {item.symbol: _position_value(item.position) for item in _active_recommendations(recommendations)}
    final_volatility = math.sqrt(_portfolio_variance(weights_after, volatilities, correlations)) if weights_after else 0.0
    return {
        "hrp": hrp,
        "black_litterman": bl,
        "systematic_trading": {
            **systematic,
            "estimated_portfolio_volatility_before_targeting": round(estimated_volatility, 4),
            "estimated_portfolio_volatility_after_targeting": round(final_volatility, 4),
            "volatility_scale": round(volatility_scale, 4),
        },
        "risk_contributions": risk_contrib,
        "model_scaled_symbols": model_scaled_symbols,
    }


def apply_portfolio_risk_controls(
    recommendations: list[Recommendation],
    *,
    risk_level: str,
    market_regime: str,
    backtest_report: dict[str, Any],
) -> dict[str, Any]:
    """Apply portfolio-level risk budget after per-symbol sizing.

    Per-symbol AFML gates already reduce each candidate. This function adds the
    portfolio manager layer: total exposure cannot exceed a regime-aware budget,
    and weak backtest quality lowers that budget for the whole basket.
    """
    gate = build_backtest_gate(backtest_report)
    base_budget = _portfolio_budget(risk_level, market_regime, gate)
    apm_profile = _build_apm_profile(recommendations, backtest_report, gate, base_budget)
    budget = min(base_budget, float(apm_profile.get("active_risk_budget") or base_budget))
    before = [_position_value(item.position) for item in recommendations]
    total_before = sum(before)
    scale = 1.0 if total_before <= budget or total_before <= 0 else budget / total_before
    sector_cap = _SECTOR_CAPS.get(str(risk_level or "balanced"), _SECTOR_CAPS["balanced"])

    scaled_symbols: list[str] = []
    sector_scaled_symbols: list[str] = []
    gated_symbols: list[str] = []
    blocked_symbols: list[str] = []
    notes: list[str] = []

    if scale < 0.999:
        notes.append(f"组合总仓位 {total_before:.1%} 超过风险预算 {budget:.1%}，组合经理按比例压缩")

    if gate.get("active"):
        notes.append(f"AFML组合闸门：{gate.get('summary')}")

    for item, old_position in zip(recommendations, before):
        if gate.get("active"):
            gated_symbols.append(item.symbol)
        new_position = old_position * scale
        if item.action == "回避":
            new_position = 0.0
            blocked_symbols.append(item.symbol)
        item.position = _format_position(new_position)
        if scale < 0.999 and old_position > 0 and item.action != "回避":
            scaled_symbols.append(item.symbol)
            item.main_risks.append("组合风险预算触发，仓位已由组合经理按比例压缩")
        adjustments = dict(item.decision_adjustments or {})
        adjustments["portfolio_risk_control"] = {
            "risk_budget": budget,
            "sector_cap": sector_cap,
            "position_before": round(old_position, 4),
            "position_after": round(new_position, 4),
            "scale": round(scale, 4),
            "market_regime": market_regime,
            "risk_level": risk_level,
            "backtest_gate": gate,
        }
        item.decision_adjustments = adjustments

    sector_exposure_before_caps = _sector_exposures(recommendations)
    for sector, exposure in sector_exposure_before_caps.items():
        if exposure <= sector_cap or exposure <= 0:
            continue
        sector_scale = sector_cap / exposure
        label = "未知行业" if sector == "unknown" else f"{sector} 行业"
        notes.append(f"{label}仓位 {exposure:.1%} 超过行业预算 {sector_cap:.1%}，组合经理按行业集中度压缩")
        for item in recommendations:
            if _sector_of(item) != sector or item.action == "回避":
                continue
            current_position = _position_value(item.position)
            if current_position <= 0:
                continue
            new_position = current_position * sector_scale
            item.position = _format_position(new_position)
            sector_scaled_symbols.append(item.symbol)
            item.main_risks.append("行业集中度预算触发，仓位已由组合经理压缩")
            adjustments = dict(item.decision_adjustments or {})
            control = dict(adjustments.get("portfolio_risk_control") or {})
            control["sector"] = sector
            control["sector_exposure_before_cap"] = round(exposure, 4)
            control["sector_scale"] = round(sector_scale, 4)
            control["position_after_sector_cap"] = round(new_position, 4)
            control["position_final"] = round(new_position, 4)
            adjustments["portfolio_risk_control"] = control
            item.decision_adjustments = adjustments

    for item in recommendations:
        adjustments = dict(item.decision_adjustments or {})
        control = dict(adjustments.get("portfolio_risk_control") or {})
        control["position_final"] = round(_position_value(item.position), 4)
        adjustments["portfolio_risk_control"] = control
        item.decision_adjustments = adjustments

    model_controls = _apply_model_caps(
        recommendations,
        risk_level=risk_level,
        budget=budget,
        backtest_report=backtest_report,
        gate=gate,
    )
    model_scaled_symbols = list(model_controls.get("model_scaled_symbols") or [])
    if model_scaled_symbols:
        notes.append(
            "APM/HRP/Black-Litterman/Systematic Trading 组合模型触发，"
            f"压缩标的：{', '.join(model_scaled_symbols)}"
        )

    total_after = sum(_position_value(item.position) for item in recommendations)
    cash = max(0.0, 1.0 - total_after)
    return {
        "risk_level": risk_level,
        "market_regime": market_regime,
        "risk_budget": budget,
        "base_risk_budget": base_budget,
        "total_position_before": round(total_before, 4),
        "total_position_after": round(total_after, 4),
        "cash_position": round(cash, 4),
        "scale": round(scale, 4),
        "sector_cap": sector_cap,
        "sector_exposure_before_caps": {key: round(value, 4) for key, value in sector_exposure_before_caps.items()},
        "sector_exposure_after_caps": {key: round(value, 4) for key, value in _sector_exposures(recommendations).items()},
        "afml_gate": gate,
        "gated_symbols": gated_symbols,
        "scaled_symbols": scaled_symbols,
        "sector_scaled_symbols": sector_scaled_symbols,
        "model_scaled_symbols": model_scaled_symbols,
        "blocked_symbols": blocked_symbols,
        "apm": apm_profile,
        "hrp": model_controls.get("hrp") or {},
        "black_litterman": model_controls.get("black_litterman") or {},
        "systematic_trading": model_controls.get("systematic_trading") or {},
        "risk_contributions": model_controls.get("risk_contributions") or {},
        "methodology": [
            "Active Portfolio Management: 用 IC、广度和传导系数估算主动风险预算。",
            "Hierarchical Risk Parity: 用行业/主题聚类和逆波动分配风险，降低高相关集中。",
            "Black-Litterman lite: 用 HRP 作为先验，再把团队评分、因子、资金流和动量观点温和融合。",
            "Systematic Trading: 用波动目标、单票上限、回撤保护和现金缓冲防止仓位失控。",
        ],
        "notes": notes,
    }


def _sector_exposures(recommendations: list[Recommendation]) -> dict[str, float]:
    exposures: dict[str, float] = {}
    for item in recommendations:
        sector = _sector_of(item)
        exposures[sector] = exposures.get(sector, 0.0) + _position_value(item.position)
    return exposures
