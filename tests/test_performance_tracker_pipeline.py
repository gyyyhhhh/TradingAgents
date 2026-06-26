from __future__ import annotations

import csv
import json

from tradingagents.recommender.performance_tracker.tracker_pipeline import PerformanceTrackerPipeline


def _write_prices(path):
    rows = []
    for index in range(22):
        date = f"2026-06-{18 + index:02d}"
        rows.append({"date": date, "symbol": "NVDA", "close": 100 + index, "high": 101 + index, "low": 99 + index})
        rows.append({"date": date, "symbol": "SPY", "close": 100 + index / 2, "high": 100 + index / 2, "low": 100 + index / 2})
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=["date", "symbol", "close", "high", "low"])
        writer.writeheader()
        writer.writerows(rows)


def test_performance_tracker_pipeline_generates_summary_and_report(tmp_path):
    recommendation_json = tmp_path / "recommendation.json"
    recommendation_json.write_text(
        json.dumps(
            {
                "market": "us_equity",
                "trade_date": "2026-06-18",
                "recommendations": [
                    {
                        "symbol": "NVDA",
                        "action": "BUY",
                        "rank": 1,
                        "final_score": 88,
                        "confidence": 0.8,
                        "position": "8%",
                        "reference_price": 100,
                        "sector": "semiconductor",
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    price_csv = tmp_path / "prices.csv"
    _write_prices(price_csv)

    result = PerformanceTrackerPipeline(tracking_dir=tmp_path / "tracking").run(
        recommendation_json=recommendation_json,
        price_csv=price_csv,
        run_id="run-1",
        output_dir=tmp_path / "out",
    )

    assert result["performance_tracker"] == "complete"
    assert result["symbols_evaluated"] == 1
    assert result["missing_price_data"] == 0
    assert (tmp_path / "out" / "performance_summary.json").exists()
    assert (tmp_path / "out" / "performance_report.md").exists()
