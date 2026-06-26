from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from tradingagents.recommender.performance_tracker.recommendation_store import snapshot_to_dict
from tradingagents.recommender.performance_tracker.tracker_pipeline import PerformanceTrackerPipeline


def main() -> int:
    parser = argparse.ArgumentParser(description="Record a recommendation.json snapshot for later performance evaluation.")
    parser.add_argument("recommendation_json")
    parser.add_argument("--tracking-dir", default=None)
    parser.add_argument("--run-id", default=None)
    parser.add_argument("--model-version", default="stable-20260626-portfolio-risk-v1")
    args = parser.parse_args()

    pipeline = PerformanceTrackerPipeline(tracking_dir=args.tracking_dir)
    snapshot, path = pipeline.record_snapshot(
        args.recommendation_json,
        run_id=args.run_id,
        model_version=args.model_version,
    )
    print(json.dumps({"snapshot": str(path), "symbols": len(snapshot.symbols), "data": snapshot_to_dict(snapshot)}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
