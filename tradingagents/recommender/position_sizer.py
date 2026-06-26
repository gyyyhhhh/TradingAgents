from __future__ import annotations

import datetime as dt
import math

from .schemas import Candidate, DeepResearchResult, Recommendation


_HORIZON_SETTINGS = {
    "intraday": {
        "label": "日内/超短线",
        "calendar_days": 1,
        "entry_min": 0.004,
        "entry_max": 0.012,
        "entry_vol_mult": 0.45,
        "breakout": 0.006,
        "stop_min": 0.012,
        "stop_max": 0.025,
        "stop_vol_mult": 1.20,
    },
    "swing": {
        "label": "短线/中短线",
        "calendar_days": 14,
        "entry_min": 0.012,
        "entry_max": 0.040,
        "entry_vol_mult": 1.30,
        "breakout": 0.012,
        "stop_min": 0.040,
        "stop_max": 0.080,
        "stop_vol_mult": 3.20,
    },
    "medium_term": {
        "label": "中线",
        "calendar_days": 45,
        "entry_min": 0.025,
        "entry_max": 0.070,
        "entry_vol_mult": 2.20,
        "breakout": 0.018,
        "stop_min": 0.070,
        "stop_max": 0.120,
        "stop_vol_mult": 5.00,
    },
    "long_term": {
        "label": "长线",
        "calendar_days": 135,
        "entry_min": 0.040,
        "entry_max": 0.100,
        "entry_vol_mult": 3.20,
        "breakout": 0.025,
        "stop_min": 0.100,
        "stop_max": 0.180,
        "stop_vol_mult": 7.00,
    },
}


def _clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, value))


def _daily_volatility(annual_volatility: float | None) -> float:
    if annual_volatility is None or not math.isfinite(annual_volatility) or annual_volatility <= 0:
        return 0.018
    return _clamp(float(annual_volatility) / math.sqrt(252), 0.006, 0.045)


def _price_decimals(price: float | None) -> int:
    if price is None:
        return 2
    if price >= 1000:
        return 1
    if price >= 1:
        return 2
    return 4


def _fmt_price(price: float | None, decimals: int) -> str:
    if price is None or not math.isfinite(price):
        return "-"
    return f"{price:.{decimals}f}"


def _parse_trade_date(value: str | None) -> dt.date:
    if value:
        try:
            return dt.date.fromisoformat(str(value)[:10])
        except ValueError:
            pass
    return dt.date.today()


def _trade_parameters(candidate: Candidate, horizon: str, trade_date: str | None = None) -> dict[str, str | float | None]:
    settings = _HORIZON_SETTINGS.get(horizon, _HORIZON_SETTINGS["swing"])
    price = candidate.last_price if candidate.last_price and candidate.last_price > 0 else None
    valid_until = _parse_trade_date(trade_date) + dt.timedelta(days=int(settings["calendar_days"]))
    validity_window = f"{settings['label']}信号约有效至 {valid_until.isoformat()}，期间若趋势、资金流或大盘环境明显变化需重新生成"
    if price is None:
        return {
            "validity_window": validity_window,
            "valid_until": valid_until.isoformat(),
            "reference_price": None,
            "entry_price_range": "缺少最新价，无法估算",
            "stop_loss_price": "缺少最新价，无法估算",
            "entry_plan": "等待数据源给出最新价后，再按关键均线/突破确认分批入场",
            "stop_loss": "缺少最新价，暂不设置固定止损价；以逐票报告中的结构破位为准",
            "take_profit": "缺少最新价，暂以压力位/趋势均线跟踪止盈",
        }

    daily_vol = _daily_volatility(candidate.volatility)
    entry_pct = _clamp(
        daily_vol * float(settings["entry_vol_mult"]),
        float(settings["entry_min"]),
        float(settings["entry_max"]),
    )
    stop_pct = _clamp(
        daily_vol * float(settings["stop_vol_mult"]),
        float(settings["stop_min"]),
        float(settings["stop_max"]),
    )
    breakout_pct = float(settings["breakout"])
    decimals = _price_decimals(price)
    pullback_price = price * (1 - entry_pct)
    breakout_price = price * (1 + breakout_pct)
    stop_price = price * (1 - stop_pct)
    first_take_profit = price * (1 + stop_pct * 1.5)
    trailing_stop = price * (1 - max(entry_pct, stop_pct * 0.45))

    return {
        "validity_window": validity_window,
        "valid_until": valid_until.isoformat(),
        "reference_price": round(price, decimals),
        "entry_price_range": f"{_fmt_price(pullback_price, decimals)} - {_fmt_price(breakout_price, decimals)}",
        "stop_loss_price": _fmt_price(stop_price, decimals),
        "entry_plan": (
            f"参考价约 {_fmt_price(price, decimals)}；优先在 {_fmt_price(pullback_price, decimals)} 附近回踩企稳分批，"
            f"或放量突破 {_fmt_price(breakout_price, decimals)} 后小仓确认"
        ),
        "stop_loss": (
            f"固定风控参考 {_fmt_price(stop_price, decimals)}；若放量跌破该价或跌破本周期关键均线，执行减仓/止损"
        ),
        "take_profit": (
            f"第一止盈参考 {_fmt_price(first_take_profit, decimals)}；若趋势延续，"
            f"用 {_fmt_price(trailing_stop, decimals)} 附近的动态保护位或10/20日均线跟踪"
        ),
    }


def _position_value(final_score: float, market_regime: str, risk_level: str, volatility: float | None) -> float:
    if final_score >= 85:
        base = 0.08
    elif final_score >= 75:
        base = 0.06
    elif final_score >= 65:
        base = 0.04
    elif final_score >= 55:
        base = 0.02
    else:
        base = 0.0
    if market_regime == "risk_off":
        base *= 0.4
    elif market_regime == "neutral":
        base *= 0.75
    if risk_level == "conservative":
        base *= 0.65
    elif risk_level == "aggressive":
        base *= 1.25
    if volatility is not None and volatility > 0.45:
        base *= 0.7
    return round(min(base, 0.10), 4)


def assign_positions(
    ranked: list[dict],
    market_regime: str,
    risk_level: str,
    horizon: str,
    top_k: int,
    trade_date: str | None = None,
) -> list[Recommendation]:
    output: list[Recommendation] = []
    for index, row in enumerate(ranked[:top_k], start=1):
        candidate: Candidate = row["candidate"]
        deep: DeepResearchResult | None = row.get("deep_result")
        final_score = float(row.get("final_score") or 0.0)
        backtest_gate = row.get("backtest_gate") or {}
        position = _position_value(final_score, market_regime, risk_level, candidate.volatility)
        position *= float(backtest_gate.get("position_multiplier") or 1.0)
        trade_params = _trade_parameters(candidate, horizon, trade_date)
        action = "买入" if final_score >= 70 else "观察" if final_score >= 55 else "回避"
        gate_forced_observe = bool(backtest_gate.get("force_observe")) and action == "买入"
        if gate_forced_observe:
            action = "观察"
        if backtest_gate.get("force_avoid"):
            action = "回避"
            position = 0.0
        reasons = list(candidate.reasons[:4])
        if deep and deep.signal:
            reasons.append(f"原交易团队信号：{deep.signal}")
        risks = list(candidate.risks[:4])
        if deep and deep.error:
            risks.append(f"逐票原交易团队分析失败：{deep.error}")
        if backtest_gate.get("active"):
            risks.append(f"回测质量闸门：{backtest_gate.get('summary')}")
        no_trade_reason = ""
        if backtest_gate.get("force_observe"):
            no_trade_reason = "回测质量不足，AFML硬闸门暂不支持直接买入"
        if backtest_gate.get("force_avoid"):
            no_trade_reason = "过拟合/稳定性风险过高，AFML硬闸门建议回避"
        confidence = round(
            min(float(backtest_gate.get("confidence_cap") or 0.95), max(0.25, final_score / 100.0)),
            3,
        )
        output.append(
            Recommendation(
                rank=index,
                symbol=candidate.symbol,
                action=action,
                position=f"{position:.1%}",
                confidence=confidence,
                final_score=round(final_score, 2),
                time_horizon=horizon,
                validity_window=str(trade_params["validity_window"]),
                valid_until=str(trade_params["valid_until"]),
                reference_price=trade_params["reference_price"],
                entry_price_range=str(trade_params["entry_price_range"]),
                stop_loss_price=str(trade_params["stop_loss_price"]),
                entry_plan=str(trade_params["entry_plan"]),
                stop_loss=str(trade_params["stop_loss"]),
                take_profit=str(trade_params["take_profit"]),
                core_reasons=reasons or ["综合因子、板块与原交易团队结论排名靠前"],
                main_risks=risks or ["若市场风险偏好转弱或板块资金流出，需降低仓位"],
                invalid_conditions=[
                    "所属板块相对强度转负",
                    "资金流连续走弱且量价结构破坏",
                    "原交易团队风险主管给出明确减仓/回避结论",
                    *list(backtest_gate.get("hard_rules") or []),
                ],
                report_dir=(deep.report_dir if deep else ""),
                no_trade_reason=no_trade_reason,
                decision_adjustments={
                    "candidate_context": {
                        "sector": candidate.sector,
                        "source": candidate.source,
                        "volatility": candidate.volatility,
                        "max_drawdown": candidate.max_drawdown,
                        "ret_20d": candidate.ret_20d,
                        "ret_60d": candidate.ret_60d,
                        "liquidity_score": candidate.liquidity_score,
                        "momentum_score": candidate.momentum_score,
                        "relative_strength_score": candidate.relative_strength_score,
                        "capital_flow_score": candidate.capital_flow_score,
                        "quality_score": candidate.quality_score,
                        "growth_score": candidate.growth_score,
                        "valuation_score": candidate.valuation_score,
                        "factor_score": candidate.factor_score,
                        "sector_score": candidate.sector_score,
                    },
                    "raw_final_score": row.get("raw_final_score"),
                    "score_components": row.get("score_components"),
                    "score_penalties": row.get("score_penalties"),
                    "backtest_gate": backtest_gate,
                },
            )
        )
    return output
