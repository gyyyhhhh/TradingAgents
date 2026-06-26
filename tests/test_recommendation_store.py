from __future__ import annotations

import json

from tradingagents.recommender.performance_tracker.recommendation_store import (
    query_snapshots,
    save_snapshot,
    snapshot_from_recommendation_json,
)


def test_snapshot_from_recommendation_json_maps_current_recommender_shape(tmp_path):
    recommendation = {
        "market": "us_equity",
        "trade_date": "2026-06-18",
        "horizon": "swing",
        "risk_level": "balanced",
        "screened_candidates": [{"symbol": "NVDA", "sector": "semiconductor"}],
        "recommendations": [
            {
                "symbol": "NVDA",
                "action": "BUY",
                "rank": 1,
                "final_score": 88.5,
                "confidence": 0.8,
                "position": "8%",
                "reference_price": 125.0,
                "stop_loss_price": "117.8",
                "take_profit": "138.5",
                "core_reasons": ["factor score strong"],
                "main_risks": ["valuation risk"],
            }
        ],
    }
    path = tmp_path / "recommendation.json"
    path.write_text(json.dumps(recommendation), encoding="utf-8")

    snapshot = snapshot_from_recommendation_json(path, run_id="run-1")

    assert snapshot.run_id == "run-1"
    assert snapshot.market == "us_equity"
    assert snapshot.symbols[0].sector == "semiconductor"
    assert snapshot.symbols[0].recommended_position == 0.08
    assert snapshot.symbols[0].stop_loss == 117.8


def test_save_and_query_snapshots(tmp_path):
    path = tmp_path / "recommendation.json"
    path.write_text(
        json.dumps(
            {
                "market": "us_equity",
                "trade_date": "2026-06-18",
                "recommendations": [{"symbol": "NVDA", "action": "BUY"}],
            }
        ),
        encoding="utf-8",
    )
    snapshot = snapshot_from_recommendation_json(path, run_id="run-1")
    saved = save_snapshot(snapshot, tmp_path / "tracking")

    rows = query_snapshots(root=tmp_path / "tracking", run_id="run-1", trade_date="2026-06-18", market="us_equity")

    assert saved.exists()
    assert len(rows) == 1
    assert rows[0].symbols[0].symbol == "NVDA"
