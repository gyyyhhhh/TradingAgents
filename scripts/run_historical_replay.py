from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from scripts.evaluate_historical_replay import build_historical_summary, write_historical_outputs
from tradingagents.recommender.performance_tracker.tracker_pipeline import PerformanceTrackerPipeline
from tradingagents.recommender.recommendation_pipeline import RecommendationPipeline, save_recommendation_artifacts


def parse_dates(value: str | list[str]) -> list[str]:
    if isinstance(value, list):
        dates: list[str] = []
        for item in value:
            dates.extend(parse_dates(item))
        return dates
    path = Path(value)
    if path.exists():
        return [line.strip() for line in path.read_text(encoding="utf-8-sig").splitlines() if line.strip() and not line.strip().startswith("#")]
    return [item.strip() for item in value.split(",") if item.strip()]


def _safe_date(value: str) -> str:
    return "".join(ch if ch.isalnum() or ch in "._-" else "_" for ch in value)[:32]


def _default_output_dir() -> Path:
    return PROJECT_ROOT / "reports" / f"historical_replay_{datetime.now().strftime('%Y%m%d_%H%M%S')}"


def run_historical_replay(
    *,
    dates: list[str],
    market: str,
    universe: str,
    price_csv: Path | str,
    output_dir: Path | str | None = None,
    tracking_dir: Path | str | None = None,
    horizon: str = "swing",
    top_k: int = 3,
    risk_level: str = "balanced",
    candidate_analysis_depth: str = "quick",
    research_depth: int = 1,
    benchmark_symbol: str | None = None,
    run_tradingagents: bool = False,
    resume: bool = True,
    recommender_factory: Callable[..., Any] = RecommendationPipeline,
) -> dict[str, Any]:
    output = Path(output_dir or _default_output_dir())
    runs_dir = output / "runs"
    evaluations_dir = output / "evaluations"
    output.mkdir(parents=True, exist_ok=True)
    tracker = PerformanceTrackerPipeline(tracking_dir=tracking_dir)
    run_records: list[dict[str, Any]] = []
    summaries: list[dict[str, Any]] = []

    for trade_date in dates:
        run_id = _safe_date(trade_date)
        run_dir = runs_dir / run_id
        recommendation_json = run_dir / "recommendation.json"
        reused = resume and recommendation_json.exists()
        if not reused:
            recommender = recommender_factory(run_tradingagents=run_tradingagents)
            result = recommender.recommend(
                market=market,
                universe=universe,
                trade_date=trade_date,
                horizon=horizon,
                top_k=top_k,
                risk_level=risk_level,
                candidate_analysis_depth=candidate_analysis_depth,
                research_depth=research_depth,
                save_dir=run_dir,
            )
            save_recommendation_artifacts(result, run_dir)
        summary, summary_path, report_path = tracker.evaluate(
            snapshot=tracker.record_snapshot(recommendation_json, run_id=run_id)[0],
            price_csv=price_csv,
            benchmark_symbol=benchmark_symbol,
            output_dir=evaluations_dir / run_id,
        )
        summary_payload = json.loads(summary_path.read_text(encoding="utf-8"))
        summary_payload["_source_summary"] = str(summary_path)
        summaries.append(summary_payload)
        run_records.append(
            {
                "trade_date": trade_date,
                "run_id": run_id,
                "recommendation_json": str(recommendation_json),
                "performance_summary": str(summary_path),
                "performance_report": str(report_path),
                "reused_recommendation": reused,
                "evaluated_recommendations": summary.evaluated_recommendations,
                "missing_price_data": summary.missing_price_data,
            }
        )

    aggregate = build_historical_summary(
        summaries,
        replay_id=output.name,
        notes=[
            "历史回放为每个交易日期保留独立运行目录。",
            "推荐快照与派生绩效输出都可由已保存的 JSON/CSV 输入重新生成。",
        ],
    )
    aggregate["runs"] = run_records
    summary_path, report_path = write_historical_outputs(aggregate, output)
    manifest = {
        "replay_id": output.name,
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "input": {
            "dates": dates,
            "market": market,
            "universe": universe,
            "horizon": horizon,
            "top_k": top_k,
            "risk_level": risk_level,
            "candidate_analysis_depth": candidate_analysis_depth,
            "research_depth": research_depth,
            "benchmark_symbol": benchmark_symbol,
            "run_tradingagents": run_tradingagents,
            "resume": resume,
            "price_csv": str(price_csv),
        },
        "runs": run_records,
        "summary": str(summary_path),
        "report": str(report_path),
    }
    (output / "historical_replay_manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    return {
        "historical_replay": "complete",
        "output_dir": str(output),
        "summary": str(summary_path),
        "report": str(report_path),
        "manifest": str(output / "historical_replay_manifest.json"),
        "runs": len(run_records),
        "total_recommendations": aggregate.get("total_recommendations"),
        "evaluated_recommendations": aggregate.get("evaluated_recommendations"),
        "missing_price_data": aggregate.get("missing_price_data"),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="在多个历史交易日期上运行推荐回放。")
    parser.add_argument("--dates", nargs="+", required=True, help="逗号分隔日期、多个日期参数，或每行一个日期的文本文件。")
    parser.add_argument("--market", required=True)
    parser.add_argument("--universe", required=True)
    parser.add_argument("--price-csv", required=True, help="用于评估后续收益的本地价格 CSV 或价格目录。")
    parser.add_argument("--output-dir", default=None)
    parser.add_argument("--tracking-dir", default=None)
    parser.add_argument("--horizon", default="swing")
    parser.add_argument("--top-k", type=int, default=3)
    parser.add_argument("--risk-level", default="balanced")
    parser.add_argument("--candidate-analysis-depth", default="quick", choices=["quick", "deep"])
    parser.add_argument("--research-depth", type=int, default=1)
    parser.add_argument("--benchmark-symbol", default=None)
    parser.add_argument("--run-tradingagents", action="store_true", help="每个回放日期都调用原 TradingAgents 团队。")
    parser.add_argument("--no-resume", action="store_true", help="即使 recommendation.json 已存在也重新计算。")
    args = parser.parse_args()

    result = run_historical_replay(
        dates=parse_dates(args.dates),
        market=args.market,
        universe=args.universe,
        price_csv=args.price_csv,
        output_dir=args.output_dir,
        tracking_dir=args.tracking_dir,
        horizon=args.horizon,
        top_k=args.top_k,
        risk_level=args.risk_level,
        candidate_analysis_depth=args.candidate_analysis_depth,
        research_depth=args.research_depth,
        benchmark_symbol=args.benchmark_symbol,
        run_tradingagents=args.run_tradingagents,
        resume=not args.no_resume,
    )
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
