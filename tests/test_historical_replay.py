from __future__ import annotations

import csv
import json
from pathlib import Path

from scripts.evaluate_historical_replay import build_historical_summary, write_historical_outputs
from scripts.run_historical_replay import parse_dates, run_historical_replay


def _write_prices(path: Path) -> None:
    rows = []
    for index in range(24):
        day = 1 + index
        date = f"2026-06-{day:02d}"
        rows.append({"date": date, "symbol": "AAA", "close": 100 + index, "high": 101 + index, "low": 99 + index})
        rows.append({"date": date, "symbol": "BBB", "close": 100 - index, "high": 101 - index, "low": 99 - index})
        rows.append({"date": date, "symbol": "SPY", "close": 100 + index * 0.4, "high": 100 + index * 0.4, "low": 100 + index * 0.4})
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=["date", "symbol", "close", "high", "low"])
        writer.writeheader()
        writer.writerows(rows)


class _FakeRecommender:
    def __init__(self, *, run_tradingagents: bool = False):
        self.run_tradingagents = run_tradingagents

    def recommend(self, **kwargs):
        trade_date = kwargs["trade_date"]
        return {
            "market": kwargs["market"],
            "asset_class": "stock",
            "trade_date": trade_date,
            "horizon": kwargs["horizon"],
            "risk_level": kwargs["risk_level"],
            "candidate_analysis_depth": kwargs["candidate_analysis_depth"],
            "universe": kwargs["universe"],
            "recommendations": [
                {
                    "symbol": "AAA",
                    "action": "BUY",
                    "rank": 1,
                    "final_score": 88,
                    "confidence": 0.82,
                    "position": "8%",
                    "reference_price": 100,
                    "stop_loss_price": 92,
                    "take_profit_price": 118,
                    "sector": "technology",
                    "reasons": ["mock strong score"],
                    "decision_adjustments": {
                        "backtest_gate": {"active": False},
                        "portfolio_risk_control": {
                            "position_before": 0.08,
                            "position_after": 0.08,
                            "position_final": 0.08,
                            "scale": 1.0,
                        },
                    },
                },
                {
                    "symbol": "BBB",
                    "action": "WATCH",
                    "rank": 2,
                    "final_score": 55,
                    "confidence": 0.45,
                    "position": "2%",
                    "reference_price": 100,
                    "sector": "defensive",
                    "reasons": ["mock weak score"],
                    "decision_adjustments": {
                        "backtest_gate": {"active": True, "summary": "mock weak AFML diagnostics"},
                        "portfolio_risk_control": {
                            "position_before": 0.05,
                            "position_after": 0.02,
                            "position_final": 0.02,
                            "scale": 0.4,
                            "backtest_gate": {"active": True, "summary": "mock weak AFML diagnostics"},
                        },
                    },
                },
            ],
            "screened_candidates": [],
            "portfolio_risk": {},
            "warnings": [],
        }


def _fake_save_recommendation_artifacts(result: dict, save_dir: Path):
    save_dir.mkdir(parents=True, exist_ok=True)
    markdown_path = save_dir / "complete_report.md"
    docx_path = save_dir / "complete_report.docx"
    json_path = save_dir / "recommendation.json"
    markdown_path.write_text("# mock\n", encoding="utf-8")
    docx_path.write_text("mock docx placeholder\n", encoding="utf-8")
    json_path.write_text(json.dumps(result, ensure_ascii=False), encoding="utf-8")
    return markdown_path, docx_path, json_path


def test_parse_dates_from_csv_and_file(tmp_path):
    assert parse_dates("2026-06-01, 2026-06-02") == ["2026-06-01", "2026-06-02"]
    assert parse_dates(["2026-06-01", "2026-06-02,2026-06-03"]) == [
        "2026-06-01",
        "2026-06-02",
        "2026-06-03",
    ]

    dates_file = tmp_path / "dates.txt"
    dates_file.write_text("# comment\n2026-06-03\n\n2026-06-04\n", encoding="utf-8")
    assert parse_dates(str(dates_file)) == ["2026-06-03", "2026-06-04"]


def test_build_historical_summary_calibrates_scores():
    summaries = [
        {
            "run_id": "2026-06-01",
            "market": "us_equity",
            "_source_summary": "one.json",
            "outcomes": [
                {
                    "symbol": "AAA",
                    "action": "BUY",
                    "final_score": 88,
                    "confidence": 0.8,
                    "recommended_position": 0.08,
                    "sector": "technology",
                    "return_5d": 0.04,
                    "return_20d": 0.12,
                    "excess_return_5d": 0.03,
                    "excess_return_20d": 0.09,
                    "max_adverse_excursion": -0.02,
                    "outperformed_benchmark": True,
                    "afml_gate_active": False,
                    "portfolio_scaled": False,
                    "missing_price_data": False,
                },
                {
                    "symbol": "BBB",
                    "action": "WATCH",
                    "final_score": 52,
                    "confidence": 0.4,
                    "recommended_position": 0.02,
                    "sector": "defensive",
                    "return_5d": -0.01,
                    "return_20d": -0.05,
                    "excess_return_5d": -0.02,
                    "excess_return_20d": -0.08,
                    "max_adverse_excursion": -0.07,
                    "outperformed_benchmark": False,
                    "afml_gate_active": True,
                    "portfolio_scaled": True,
                    "missing_price_data": False,
                },
            ],
        }
    ]

    summary = build_historical_summary(summaries, replay_id="unit")

    assert summary["historical_replay"] == "complete"
    assert summary["total_runs"] == 1
    assert summary["total_recommendations"] == 2
    assert summary["evaluated_recommendations"] == 2
    assert summary["by_action"]["BUY"]["avg_excess_return_20d"] == 0.09
    assert summary["by_score_bucket"]["80+"]["count"] == 1
    assert summary["by_afml_gate"]["afml_gated"]["avg_excess_return_20d"] == -0.08
    assert summary["by_portfolio_scaled"]["portfolio_scaled"]["avg_max_adverse_excursion"] == -0.07
    assert summary["calibration_spreads"]["high_score_minus_low_score_excess_20d"] == 0.17
    assert summary["score_calibration"]["higher_score_better"] is True


def test_score_calibration_recommends_thresholds_with_sample_warning():
    outcomes = []
    for symbol, score, excess, ret, mae, beat in [
        ("A95", 95, 0.11, 0.14, -0.02, True),
        ("A88", 88, 0.07, 0.10, -0.03, True),
        ("A76", 76, 0.04, 0.07, -0.03, True),
        ("A64", 64, -0.02, 0.00, -0.06, False),
        ("A54", 54, -0.06, -0.04, -0.09, False),
        ("A42", 42, -0.08, -0.06, -0.12, False),
    ]:
        outcomes.append(
            {
                "symbol": symbol,
                "action": "BUY" if score >= 70 else "WATCH" if score >= 55 else "AVOID",
                "final_score": score,
                "confidence": score / 100,
                "recommended_position": 0.05,
                "sector": "mock",
                "return_5d": ret / 2,
                "return_20d": ret,
                "excess_return_5d": excess / 2,
                "excess_return_20d": excess,
                "max_adverse_excursion": mae,
                "outperformed_benchmark": beat,
                "missing_price_data": False,
            }
        )

    summary = build_historical_summary(
        [{"run_id": "calibration", "market": "us_equity", "_source_summary": "calibration.json", "outcomes": outcomes}],
        replay_id="calibration",
    )

    assert summary["score_buckets"]["90-100"]["count"] == 1
    assert summary["score_buckets"]["80-89"]["count"] == 1
    assert summary["score_buckets"]["70-79"]["avg_excess_return_20d"] == 0.04
    assert summary["recommended_thresholds"]["buy_threshold"] == 75
    assert summary["recommended_thresholds"]["avoid_below"] == 70
    assert summary["recommended_thresholds"]["auto_apply"] is False
    assert summary["recommended_thresholds"]["status"] == "exploratory"
    assert summary["sample_diagnostics"]["sample_quality"] == "very_thin"
    assert any(item["threshold"] == 75 and item["sample_ok"] for item in summary["threshold_candidates"])


def test_run_historical_replay_generates_batch_outputs(tmp_path, monkeypatch):
    monkeypatch.setattr("scripts.run_historical_replay.save_recommendation_artifacts", _fake_save_recommendation_artifacts)
    price_csv = tmp_path / "prices.csv"
    _write_prices(price_csv)

    result = run_historical_replay(
        dates=["2026-06-01", "2026-06-02"],
        market="us_equity",
        universe="mock",
        price_csv=price_csv,
        output_dir=tmp_path / "historical",
        tracking_dir=tmp_path / "tracking",
        top_k=2,
        benchmark_symbol="SPY",
        recommender_factory=_FakeRecommender,
    )

    assert result["historical_replay"] == "complete"
    assert result["runs"] == 2
    assert result["total_recommendations"] == 4
    assert result["evaluated_recommendations"] == 4
    assert (tmp_path / "historical" / "historical_replay_summary.json").exists()
    assert (tmp_path / "historical" / "historical_replay_report.md").exists()
    assert (tmp_path / "historical" / "historical_replay_manifest.json").exists()
    assert (tmp_path / "historical" / "runs" / "2026-06-01" / "recommendation.json").exists()
    assert (tmp_path / "historical" / "evaluations" / "2026-06-01" / "performance_summary.json").exists()
    summary = json.loads((tmp_path / "historical" / "historical_replay_summary.json").read_text(encoding="utf-8"))
    assert summary["by_afml_gate"]["afml_gated"]["count"] == 2
    assert summary["by_portfolio_scaled"]["portfolio_scaled"]["count"] == 2


def test_write_historical_outputs(tmp_path):
    summary = build_historical_summary([], replay_id="empty")
    summary_path, report_path = write_historical_outputs(summary, tmp_path)

    assert json.loads(summary_path.read_text(encoding="utf-8"))["replay_id"] == "empty"
    report_text = report_path.read_text(encoding="utf-8")
    assert "历史推荐回放评估报告" in report_text
    assert "阈值建议" in report_text
    assert "阈值候选" in report_text
