from __future__ import annotations

from statistics import mean

from .schemas import Candidate


def analyze_capital_flow(candidates: list[Candidate], market: str) -> dict:
    scores = [candidate.capital_flow_score for candidate in candidates if candidate.capital_flow_score > 0]
    average = mean(scores) if scores else 50.0
    if average >= 65:
        flow_state = "inflow"
    elif average <= 42:
        flow_state = "outflow"
    else:
        flow_state = "mixed"
    leaders = sorted(candidates, key=lambda item: item.capital_flow_score, reverse=True)[:5]
    return {
        "market": market,
        "flow_state": flow_state,
        "average_flow_score": round(float(average), 2),
        "leaders": [
            {
                "symbol": item.symbol,
                "sector": item.sector,
                "capital_flow_score": round(item.capital_flow_score, 2),
                "reason": "成交量相对近期均量放大，资金关注度较高",
            }
            for item in leaders
        ],
    }
