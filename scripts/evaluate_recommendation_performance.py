from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from tradingagents.recommender.performance_tracker.tracker_pipeline import PerformanceTrackerPipeline


def main() -> int:
    parser = argparse.ArgumentParser(description="Evaluate recommendation snapshot outcomes against local price CSV data.")
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--snapshot")
    source.add_argument("--recommendation-json")
    parser.add_argument("--price-csv", required=True)
    parser.add_argument("--tracking-dir", default=None)
    parser.add_argument("--output-dir", default=None)
    parser.add_argument("--run-id", default=None)
    parser.add_argument("--model-version", default="stable-20260626-portfolio-risk-v1")
    parser.add_argument("--benchmark-symbol", default=None)
    args = parser.parse_args()

    pipeline = PerformanceTrackerPipeline(tracking_dir=args.tracking_dir)
    if args.recommendation_json:
        result = pipeline.run(
            recommendation_json=args.recommendation_json,
            price_csv=args.price_csv,
            run_id=args.run_id,
            model_version=args.model_version,
            benchmark_symbol=args.benchmark_symbol,
            output_dir=args.output_dir,
        )
    else:
        summary, summary_path, report_path = pipeline.evaluate(
            snapshot_path=args.snapshot,
            price_csv=args.price_csv,
            benchmark_symbol=args.benchmark_symbol,
            output_dir=args.output_dir,
        )
        result = {
            "performance_tracker": "complete",
            "summary_path": str(summary_path),
            "report_path": str(report_path),
            "symbols_evaluated": summary.evaluated_recommendations,
            "missing_price_data": summary.missing_price_data,
            "summary_generated": summary_path.exists(),
            "report_generated": report_path.exists(),
        }
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
