from __future__ import annotations

import re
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


def _position_value(position: str) -> float:
    match = re.search(r"-?\d+(?:\.\d+)?", str(position or ""))
    if not match:
        return 0.0
    value = float(match.group(0))
    return value / 100.0 if value > 1 else value


def _format_position(value: float) -> str:
    return f"{max(0.0, min(1.0, value)):.1%}"


def _sector_of(item: Recommendation) -> str:
    adjustments = item.decision_adjustments or {}
    context = adjustments.get("candidate_context") or {}
    return str(context.get("sector") or "unknown")


def _portfolio_budget(risk_level: str, market_regime: str, gate: dict[str, Any]) -> float:
    base = _BASE_RISK_BUDGETS.get(str(risk_level or "balanced"), _BASE_RISK_BUDGETS["balanced"])
    regime_multiplier = _MARKET_REGIME_MULTIPLIERS.get(str(market_regime or "neutral"), 0.75)
    gate_multiplier = float(gate.get("position_multiplier") or 1.0)
    if gate.get("force_observe"):
        gate_multiplier = min(gate_multiplier, 0.65)
    if gate.get("force_avoid"):
        gate_multiplier = min(gate_multiplier, 0.30)
    return round(max(0.0, min(0.90, base * regime_multiplier * gate_multiplier)), 4)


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
    budget = _portfolio_budget(risk_level, market_regime, gate)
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

    total_after = sum(_position_value(item.position) for item in recommendations)
    cash = max(0.0, 1.0 - total_after)
    return {
        "risk_level": risk_level,
        "market_regime": market_regime,
        "risk_budget": budget,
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
        "blocked_symbols": blocked_symbols,
        "notes": notes,
    }


def _sector_exposures(recommendations: list[Recommendation]) -> dict[str, float]:
    exposures: dict[str, float] = {}
    for item in recommendations:
        sector = _sector_of(item)
        exposures[sector] = exposures.get(sector, 0.0) + _position_value(item.position)
    return exposures
