from __future__ import annotations

import math
from statistics import mean

from .schemas import Candidate


def _safe_float(value: float | int | None, default: float = 0.0) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return default
    return number if math.isfinite(number) else default


def _sample_std(values: list[float]) -> float:
    if len(values) < 2:
        return 0.0
    avg = mean(values)
    variance = sum((item - avg) ** 2 for item in values) / (len(values) - 1)
    return math.sqrt(max(0.0, variance))


def _clamp(value: float, low: float = 0.0, high: float = 1.0) -> float:
    return max(low, min(high, value))


def _sharpe_proxy(returns: list[float]) -> float:
    dispersion = _sample_std(returns)
    if not returns or dispersion <= 1e-9:
        return 0.0
    return mean(returns) / dispersion * math.sqrt(min(len(returns), 12))


def _sortino_proxy(returns: list[float]) -> float:
    downside = [min(0.0, item) for item in returns]
    downside_std = _sample_std(downside)
    if not returns or downside_std <= 1e-9:
        return 0.0
    return mean(returns) / downside_std * math.sqrt(min(len(returns), 12))


def _walk_forward_stability(ret_20d: list[float], ret_60d: list[float]) -> float:
    pairs = [(short, medium) for short, medium in zip(ret_20d, ret_60d) if short or medium]
    if not pairs:
        return 0.0
    same_direction = sum(1 for short, medium in pairs if short == 0 or medium == 0 or short * medium > 0) / len(pairs)
    avg_short = mean(short for short, _ in pairs)
    avg_medium = mean(medium for _, medium in pairs)
    drift = abs(avg_short - avg_medium) / max(abs(avg_medium), 0.02)
    drift_score = 1.0 - _clamp(drift, 0.0, 1.0)
    return round(_clamp(same_direction * 0.65 + drift_score * 0.35), 4)


def _deflated_sharpe_proxy(sharpe: float, sample_size: int, effective_trials: int) -> float:
    if sample_size <= 1:
        return -1.0
    multiple_testing_haircut = math.sqrt(math.log(max(effective_trials, 2)) / max(sample_size - 1, 1))
    small_sample_haircut = 1.0 / math.sqrt(sample_size)
    return round(sharpe - multiple_testing_haircut - small_sample_haircut, 4)


def _pbo_proxy(
    *,
    sample_size: int,
    win_rate: float,
    avg_drawdown: float,
    dispersion: float,
    stability: float,
    deflated_sharpe: float,
) -> float:
    thin_sample_penalty = _clamp((5 - sample_size) / 5.0, 0.0, 0.55)
    unstable_penalty = (1.0 - stability) * 0.25
    dispersion_penalty = _clamp(dispersion / 0.18, 0.0, 0.25)
    drawdown_penalty = _clamp(abs(min(avg_drawdown, 0.0)) / 0.30, 0.0, 0.25)
    weak_win_penalty = _clamp((0.50 - win_rate) / 0.50, 0.0, 0.20)
    sharpe_penalty = 0.18 if deflated_sharpe < 0 else 0.0
    return round(_clamp(thin_sample_penalty + unstable_penalty + dispersion_penalty + drawdown_penalty + weak_win_penalty + sharpe_penalty), 4)


def _risk_bucket(value: float) -> str:
    if value >= 0.70:
        return "high"
    if value >= 0.45:
        return "medium"
    return "low"


def validate_strategy(candidates: list[Candidate], market: str, horizon: str) -> dict:
    if not candidates:
        return {
            "strategy_name": "adaptive_factor_screen_v1",
            "status": "insufficient_data",
            "valid": False,
            "score": 0.0,
            "warning": "没有足够候选股可做轻量验证",
            "sample_quality": "none",
            "pbo_proxy": 1.0,
            "deflated_sharpe_proxy": -1.0,
            "walk_forward_stability": 0.0,
            "overfitting_risk": "high",
            "methodology_notes": [
                "候选池为空，无法生成 AFML 风格的轻量防过拟合诊断。",
                "不得把该结果解读为策略有效性证明。",
            ],
        }
    returns = [_safe_float(item.ret_20d) for item in candidates]
    medium_returns = [_safe_float(item.ret_60d) for item in candidates]
    drawdowns = [_safe_float(item.max_drawdown) for item in candidates]
    sample_size = len(candidates)
    avg_return = mean(returns) if returns else 0.0
    avg_drawdown = mean(drawdowns)
    win_rate = sum(1 for value in returns if value > 0) / sample_size
    dispersion = _sample_std(returns)
    sharpe = _sharpe_proxy(returns)
    sortino = _sortino_proxy(returns)
    stability = _walk_forward_stability(returns, medium_returns)
    effective_trials = max(3, sample_size * 2)
    deflated_sharpe = _deflated_sharpe_proxy(sharpe, sample_size, effective_trials)
    pbo = _pbo_proxy(
        sample_size=sample_size,
        win_rate=win_rate,
        avg_drawdown=avg_drawdown,
        dispersion=dispersion,
        stability=stability,
        deflated_sharpe=deflated_sharpe,
    )
    raw_score = 50.0 + avg_return * 140.0 + win_rate * 25.0 + max(avg_drawdown, -0.30) * 60.0
    raw_score += stability * 12.0 + min(max(deflated_sharpe, -2.0), 2.0) * 5.0
    overfit_penalty = pbo * 22.0 + max(0.0, -deflated_sharpe) * 4.0
    score = raw_score - overfit_penalty
    score = max(0.0, min(100.0, score))
    sample_quality = "ok" if sample_size >= 5 else "thin_sample" if sample_size >= 3 else "very_thin_sample"
    warning_parts: list[str] = []
    if sample_size < 3:
        warning_parts.append("样本很少，只能作为弱门槛参考")
    elif sample_size < 5:
        warning_parts.append("样本偏少，已对分数做防过拟合折扣")
    if pbo >= 0.70:
        warning_parts.append("PBO 代理风险偏高，不允许把回测摘要解读为强验证")
    elif pbo >= 0.45:
        warning_parts.append("PBO 代理风险中等，需结合逐票团队结论")
    if deflated_sharpe < 0:
        warning_parts.append("Deflated Sharpe 代理为负，疑似多重筛选后的绩效膨胀")
    return {
        "strategy_name": "adaptive_factor_screen_v1",
        "market": market,
        "horizon": horizon,
        "status": "ok" if sample_size >= 3 else "thin_sample",
        "valid": score >= 45.0 and pbo < 0.80,
        "score": round(score, 2),
        "raw_score": round(max(0.0, min(100.0, raw_score)), 2),
        "avg_20d_return": round(avg_return, 4),
        "avg_drawdown": round(avg_drawdown, 4),
        "win_rate": round(win_rate, 4),
        "return_dispersion": round(dispersion, 4),
        "sharpe_proxy": round(sharpe, 4),
        "sortino_proxy": round(sortino, 4),
        "deflated_sharpe_proxy": deflated_sharpe,
        "walk_forward_stability": stability,
        "pbo_proxy": pbo,
        "overfitting_risk": _risk_bucket(pbo),
        "overfit_penalty": round(overfit_penalty, 2),
        "effective_trials": effective_trials,
        "sample_size": sample_size,
        "sample_quality": sample_quality,
        "warning": "；".join(warning_parts),
        "methodology_notes": [
            "该验证是候选池层面的轻量代理诊断，不等同完整 CPCV、Purged K-Fold 或真实样本外回测。",
            "PBO代理、Deflated Sharpe代理和稳定性折扣用于降低多重筛选、样本过少和回测过拟合带来的虚假优势风险。",
        ],
    }
