from __future__ import annotations

from tradingagents.recommender.candidate_ranker import rank_candidates
from tradingagents.recommender.schemas import Candidate


def test_rank_candidates_exposes_components_penalties_and_afml_gate():
    candidates = [
        Candidate(
            symbol="AAA",
            sector="Tech",
            factor_score=80,
            sector_score=75,
            capital_flow_score=85,
            liquidity_score=90,
            volatility=0.25,
        ),
        Candidate(
            symbol="BBB",
            sector="Tech",
            factor_score=78,
            sector_score=70,
            capital_flow_score=40,
            liquidity_score=30,
            volatility=0.55,
        ),
    ]

    ranked = rank_candidates(
        candidates,
        deep_results=[],
        backtest_report={
            "score": 60,
            "pbo_proxy": 0.7,
            "deflated_sharpe_proxy": -0.1,
            "walk_forward_stability": 0.35,
            "sample_quality": "thin_sample",
        },
    )

    top = ranked[0]
    assert "capital_flow_score" in top["score_components"]
    assert "concentration_penalty" in top["score_penalties"]
    assert top["backtest_gate"]["active"]
    assert top["final_score"] <= top["raw_final_score"]
