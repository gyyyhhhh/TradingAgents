from __future__ import annotations

import math
from typing import Any


def _safe_float(value: Any, default: float = 0.0) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return default
    return number if math.isfinite(number) else default


def _clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, value))


def build_backtest_gate(backtest_report: dict[str, Any] | None) -> dict[str, Any]:
    """Translate AFML-style backtest diagnostics into decision constraints.

    The current diagnostics are candidate-pool proxies, not a full CPCV/OOS
    proof for each stock. The gate therefore applies portfolio-level caution:
    lower score, lower confidence, smaller position, and prevent high-conviction
    BUY calls when overfitting or stability risk is poor.
    """
    report = backtest_report or {}
    pbo = _safe_float(report.get("pbo_proxy"), 0.0)
    dsr = _safe_float(report.get("deflated_sharpe_proxy"), 0.0)
    stability = _safe_float(report.get("walk_forward_stability"), 1.0)
    valid = bool(report.get("valid", True))
    sample_quality = str(report.get("sample_quality") or "unknown")

    score_multiplier = 1.0
    position_multiplier = 1.0
    confidence_cap = 0.95
    force_observe = False
    force_avoid = False
    reasons: list[str] = []
    hard_rules: list[str] = []

    if pbo > 0.80:
        score_multiplier *= 0.62
        position_multiplier *= 0.35
        confidence_cap = min(confidence_cap, 0.45)
        force_observe = True
        reasons.append(f"PBO代理 {pbo:.2f} 极高，候选池疑似过拟合")
        hard_rules.append("PBO代理超过0.80时禁止高置信度买入")
    elif pbo > 0.60:
        score_multiplier *= 0.75
        position_multiplier *= 0.65
        confidence_cap = min(confidence_cap, 0.55)
        force_observe = True
        reasons.append(f"PBO代理 {pbo:.2f} 偏高，买入建议降级观察")
        hard_rules.append("PBO代理超过0.60时压低分数、置信度和仓位")
    elif pbo > 0.45:
        score_multiplier *= 0.88
        position_multiplier *= 0.80
        confidence_cap = min(confidence_cap, 0.70)
        reasons.append(f"PBO代理 {pbo:.2f} 中等，需要仓位折扣")

    if dsr < 0:
        score_multiplier *= 0.82
        position_multiplier *= 0.50
        confidence_cap = min(confidence_cap, 0.55)
        force_observe = True
        reasons.append(f"Deflated Sharpe代理 {dsr:.2f} 为负，不支持直接买入")
        hard_rules.append("Deflated Sharpe代理为负时BUY降级为观察")

    if stability < 0.40:
        score_multiplier *= 0.85
        position_multiplier *= 0.50
        confidence_cap = min(confidence_cap, 0.65)
        force_observe = True
        reasons.append(f"Walk-forward稳定性 {stability:.2f} 偏弱，仓位减半")
        hard_rules.append("Walk-forward稳定性低于0.40时仓位减半")
    elif stability < 0.55:
        score_multiplier *= 0.92
        position_multiplier *= 0.75
        confidence_cap = min(confidence_cap, 0.75)
        reasons.append(f"Walk-forward稳定性 {stability:.2f} 一般，降低仓位")

    if sample_quality == "very_thin_sample":
        score_multiplier *= 0.80
        position_multiplier *= 0.50
        confidence_cap = min(confidence_cap, 0.50)
        force_observe = True
        reasons.append("样本质量很薄，不能给大仓位或高置信买入")
        hard_rules.append("very_thin_sample时BUY降级为观察")
    elif sample_quality == "thin_sample":
        score_multiplier *= 0.90
        position_multiplier *= 0.75
        confidence_cap = min(confidence_cap, 0.68)
        reasons.append("样本偏少，仓位和置信度打折")

    if not valid:
        score_multiplier *= 0.75
        position_multiplier *= 0.40
        confidence_cap = min(confidence_cap, 0.50)
        force_observe = True
        reasons.append("策略回测有效性未通过，禁止高置信度推荐")
        hard_rules.append("backtest_report.valid=false时BUY降级为观察")

    if pbo >= 0.90 or (dsr < -1.0 and stability < 0.30):
        force_avoid = True
        force_observe = True
        position_multiplier = min(position_multiplier, 0.20)
        confidence_cap = min(confidence_cap, 0.40)
        reasons.append("过拟合与稳定性风险叠加，建议回避或仅观察")
        hard_rules.append("极端过拟合风险下可强制回避")

    active = bool(reasons)
    summary = "；".join(reasons)
    return {
        "active": active,
        "pbo_proxy": round(pbo, 4),
        "deflated_sharpe_proxy": round(dsr, 4),
        "walk_forward_stability": round(stability, 4),
        "sample_quality": sample_quality,
        "score_multiplier": round(_clamp(score_multiplier, 0.0, 1.0), 4),
        "position_multiplier": round(_clamp(position_multiplier, 0.0, 1.0), 4),
        "confidence_cap": round(_clamp(confidence_cap, 0.25, 0.95), 4),
        "force_observe": force_observe,
        "force_avoid": force_avoid,
        "summary": summary,
        "reasons": reasons,
        "hard_rules": hard_rules,
    }
