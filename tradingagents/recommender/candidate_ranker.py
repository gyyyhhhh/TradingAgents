from __future__ import annotations

import re

from .decision_gates import build_backtest_gate
from .schemas import Candidate, DeepResearchResult


def tradingagents_score(result: DeepResearchResult | None) -> float:
    if result is None:
        return 50.0
    text = " ".join([result.signal, result.final_decision, result.trader_plan]).lower()
    if result.error:
        return 35.0
    if re.search(r"\b(strong buy|buy|overweight)\b", text) or any(word in text for word in ("看多", "买入", "增持")):
        return 78.0
    if re.search(r"\b(sell|underweight|avoid)\b", text) or any(word in text for word in ("看空", "卖出", "减仓", "回避")):
        return 28.0
    if re.search(r"\b(hold|neutral)\b", text) or any(word in text for word in ("观望", "观察", "中性", "持有")):
        return 55.0
    return 50.0


def rank_candidates(
    candidates: list[Candidate],
    deep_results: list[DeepResearchResult],
    backtest_report: dict,
) -> list[dict]:
    by_symbol = {item.symbol: item for item in deep_results}
    backtest_score = float(backtest_report.get("score") or 50.0)
    backtest_gate = build_backtest_gate(backtest_report)
    sector_counts: dict[str, int] = {}
    for candidate in candidates:
        sector_counts[candidate.sector or "unknown"] = sector_counts.get(candidate.sector or "unknown", 0) + 1
    ranked: list[dict] = []
    for candidate in candidates:
        deep = by_symbol.get(candidate.symbol)
        ta_score = tradingagents_score(deep)
        risk_score = 100.0
        if candidate.max_drawdown is not None:
            risk_score += max(float(candidate.max_drawdown), -0.40) * 120.0
        if candidate.volatility is not None:
            risk_score -= max(0.0, float(candidate.volatility) - 0.45) * 35.0
        risk_score = max(0.0, min(100.0, risk_score))
        components = {
            "factor_score": candidate.factor_score * 0.22,
            "sector_score": candidate.sector_score * 0.14,
            "tradingagents_score": ta_score * 0.24,
            "capital_flow_score": candidate.capital_flow_score * 0.12,
            "backtest_score": backtest_score * 0.10,
            "risk_score": risk_score * 0.12,
            "liquidity_score": candidate.liquidity_score * 0.06,
        }
        penalties = {
            "liquidity_penalty": max(0.0, 55.0 - candidate.liquidity_score) * 0.12,
            "concentration_penalty": max(0, sector_counts.get(candidate.sector or "unknown", 0) - 1) * 1.5,
        }
        raw_final = sum(components.values()) - sum(penalties.values())
        final = raw_final * float(backtest_gate.get("score_multiplier") or 1.0)
        ranked.append(
            {
                "candidate": candidate,
                "deep_result": deep,
                "tradingagents_score": round(ta_score, 2),
                "risk_score": round(risk_score, 2),
                "raw_final_score": round(max(0.0, min(100.0, raw_final)), 2),
                "final_score": round(max(0.0, min(100.0, final)), 2),
                "score_components": {key: round(value, 2) for key, value in components.items()},
                "score_penalties": {key: round(value, 2) for key, value in penalties.items()},
                "backtest_gate": backtest_gate,
            }
        )
    ranked.sort(key=lambda item: item["final_score"], reverse=True)
    return ranked
