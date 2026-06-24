from __future__ import annotations

import math
from typing import Any

import pandas as pd

from tradingagents.dataflows.market_data_validator import fetch_latest_public_quote
from tradingagents.dataflows.stockstats_utils import load_ohlcv
from tradingagents.dataflows.symbol_utils import normalize_symbol

from .schemas import Candidate
from .sector_analyzer import sector_for_symbol


def _score_pct(value: float | None, low: float, high: float) -> float:
    if value is None or not math.isfinite(value):
        return 50.0
    if high == low:
        return 50.0
    return max(0.0, min(100.0, (value - low) / (high - low) * 100.0))


def _return_at(close: pd.Series, days: int) -> float | None:
    if len(close) <= days:
        return None
    start = float(close.iloc[-days - 1])
    end = float(close.iloc[-1])
    if start <= 0:
        return None
    return end / start - 1.0


def _max_drawdown(close: pd.Series, lookback: int = 60) -> float | None:
    series = close.dropna().tail(lookback)
    if len(series) < 5:
        return None
    peak = series.cummax()
    dd = series / peak - 1.0
    return float(dd.min())


def _annual_vol(close: pd.Series, lookback: int = 60) -> float | None:
    returns = close.pct_change().dropna().tail(lookback)
    if len(returns) < 10:
        return None
    return float(returns.std(ddof=1) * math.sqrt(252))


def candidate_from_frame(symbol: str, frame: pd.DataFrame, source: str = "") -> Candidate | None:
    if frame is None or frame.empty or "Close" not in frame.columns:
        return None
    close = pd.to_numeric(frame["Close"], errors="coerce").dropna()
    if len(close) < 20:
        return None
    volume = pd.to_numeric(frame["Volume"], errors="coerce").dropna() if "Volume" in frame.columns else close.iloc[0:0]
    last = float(close.iloc[-1])
    ret_20 = _return_at(close, 20)
    ret_60 = _return_at(close, 60)
    sma20 = float(close.tail(20).mean())
    sma50 = float(close.tail(50).mean()) if len(close) >= 50 else sma20
    vol_ratio = 1.0
    if len(volume) >= 20:
        avg_volume = float(volume.tail(20).mean())
        if avg_volume > 0:
            vol_ratio = float(volume.iloc[-1]) / avg_volume
    momentum = _score_pct(ret_20, -0.08, 0.18)
    relative = _score_pct(ret_60, -0.12, 0.30)
    trend_bonus = 8.0 if last >= sma20 else -8.0
    trend_bonus += 6.0 if last >= sma50 else -6.0
    capital_flow = _score_pct(vol_ratio, 0.65, 2.0)
    liquidity = 65.0 if len(volume) == 0 else _score_pct(float(volume.tail(20).mean()), 0.0, float(volume.tail(20).quantile(0.9) or 1.0))
    volatility = _annual_vol(close)
    drawdown = _max_drawdown(close)
    risk_penalty = max(0.0, ((volatility or 0.0) - 0.45) * 28.0)
    candidate = Candidate(
        symbol=symbol,
        sector=sector_for_symbol(symbol),
        source=source or frame.attrs.get("source", "free_ohlcv"),
        last_price=round(last, 4),
        liquidity_score=round(liquidity, 2),
        momentum_score=round(max(0.0, min(100.0, momentum + trend_bonus - risk_penalty)), 2),
        relative_strength_score=round(max(0.0, min(100.0, relative + trend_bonus / 2)), 2),
        capital_flow_score=round(capital_flow, 2),
        volatility=volatility,
        max_drawdown=drawdown,
        ret_20d=ret_20,
        ret_60d=ret_60,
    )
    if candidate.momentum_score >= 60:
        candidate.reasons.append("价格站上关键均线，20日动量较强")
    if candidate.capital_flow_score >= 60:
        candidate.reasons.append("量能相对近期均值放大")
    if drawdown is not None and drawdown < -0.20:
        candidate.risks.append("近阶段回撤偏大，需要降低仓位或等待确认")
    return candidate


def _apply_live_quote(candidate: Candidate, trade_date: str) -> str | None:
    """Refresh the report reference price with a near-current free quote."""
    try:
        quote = fetch_latest_public_quote(candidate.symbol, trade_date)
    except Exception as exc:  # noqa: BLE001 - screeners should keep moving
        return str(exc)

    raw_price = quote.get("price")
    try:
        live_price = float(raw_price)
    except (TypeError, ValueError):
        return f"live quote from {quote.get('source') or 'unknown'} has no numeric price"
    if live_price <= 0 or not math.isfinite(live_price):
        return f"live quote from {quote.get('source') or 'unknown'} has invalid price"

    previous_price = candidate.last_price
    candidate.last_price = round(live_price, 4)

    source = str(quote.get("source") or "public_quote")
    if source not in str(candidate.source):
        candidate.source = f"{candidate.source}+live:{source}" if candidate.source else f"live:{source}"

    if previous_price and previous_price > 0:
        drift = abs(live_price - float(previous_price)) / max(abs(float(previous_price)), 0.01)
        if drift > 0.03:
            candidate.risks.append(f"最新公共报价相对历史收盘偏离 {drift:.1%}，入场价需重新确认")

    candidate.reasons.append(f"参考价已用免费公共报价源 {source} 更新")
    return None


def screen_stocks(symbols: list[str], trade_date: str, horizon: str) -> tuple[list[Candidate], list[str]]:
    candidates: list[Candidate] = []
    warnings: list[str] = []
    for raw_symbol in symbols:
        symbol = normalize_symbol(raw_symbol)
        try:
            frame = load_ohlcv(symbol, trade_date)
            candidate = candidate_from_frame(symbol, frame)
            if candidate is None:
                warnings.append(f"{symbol}: 数据不足，无法进入股票筛选器")
                continue
            floor = 45.0 if horizon in {"medium_term", "long_term"} else 40.0
            if candidate.momentum_score < floor and candidate.relative_strength_score < floor:
                warnings.append(f"{symbol}: 动量和相对强度不足，初筛剔除")
                continue
            live_warning = _apply_live_quote(candidate, trade_date)
            if live_warning:
                warnings.append(f"{symbol}: 最新公共报价不可用，沿用历史 OHLCV 收盘价：{live_warning}")
            candidates.append(candidate)
        except Exception as exc:
            warnings.append(f"{symbol}: 行情读取失败，跳过：{exc}")
    return candidates, warnings


def candidates_to_dicts(candidates: list[Candidate]) -> list[dict[str, Any]]:
    return [candidate.to_dict() for candidate in candidates]
