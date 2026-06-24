from __future__ import annotations

from .schemas import Candidate


WEIGHTS_BY_MARKET = {
    "a_share": {
        "sector_score": 0.22,
        "capital_flow_score": 0.24,
        "momentum_score": 0.22,
        "relative_strength_score": 0.18,
        "liquidity_score": 0.09,
        "quality_score": 0.05,
    },
    "us_equity": {
        "momentum_score": 0.22,
        "relative_strength_score": 0.22,
        "sector_score": 0.18,
        "capital_flow_score": 0.14,
        "quality_score": 0.12,
        "growth_score": 0.07,
        "valuation_score": 0.05,
    },
    "hk_equity": {
        "momentum_score": 0.20,
        "relative_strength_score": 0.20,
        "sector_score": 0.18,
        "capital_flow_score": 0.18,
        "liquidity_score": 0.12,
        "quality_score": 0.08,
        "valuation_score": 0.04,
    },
    "crypto": {
        "momentum_score": 0.25,
        "relative_strength_score": 0.20,
        "capital_flow_score": 0.25,
        "liquidity_score": 0.15,
        "sector_score": 0.10,
        "quality_score": 0.05,
    },
}


def score_factors(candidates: list[Candidate], market: str, sector_report: dict) -> list[Candidate]:
    sector_scores = {
        item["sector"]: float(item.get("score") or 50.0)
        for item in sector_report.get("leading_sectors", [])
    }
    weights = WEIGHTS_BY_MARKET.get(market, WEIGHTS_BY_MARKET["us_equity"])
    for candidate in candidates:
        candidate.sector_score = round(sector_scores.get(candidate.sector, 50.0), 2)
        candidate.quality_score = 55.0 if candidate.max_drawdown is None else max(0.0, min(100.0, 70.0 + float(candidate.max_drawdown) * 100.0))
        candidate.growth_score = max(0.0, min(100.0, 50.0 + float(candidate.ret_60d or 0.0) * 120.0))
        candidate.valuation_score = 50.0
        factor_score = 0.0
        for field, weight in weights.items():
            factor_score += float(getattr(candidate, field, 50.0) or 50.0) * weight
        candidate.factor_score = round(max(0.0, min(100.0, factor_score)), 2)
        candidate.pre_score = round(
            candidate.factor_score * 0.70
            + candidate.sector_score * 0.15
            + candidate.liquidity_score * 0.10
            + candidate.capital_flow_score * 0.05,
            2,
        )
        candidate.reasons.append(f"多因子预评分 {candidate.pre_score:.1f}，主导因子为动量/相对强度/资金流")
    return sorted(candidates, key=lambda item: item.pre_score, reverse=True)
