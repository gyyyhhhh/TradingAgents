from __future__ import annotations

from pathlib import Path
from typing import Any

from .benchmark_calculator import BenchmarkCalculator
from .outcome_calculator import OutcomeCalculator
from .performance_reporter import build_summary, summary_to_dict, write_performance_outputs
from .price_loader import CsvPriceLoader, PriceLoader
from .recommendation_store import (
    DEFAULT_TRACKING_DIR,
    load_snapshot,
    save_snapshot,
    snapshot_from_recommendation_json,
)
from .schemas import PerformanceSummary, RecommendationSnapshot


class PerformanceTrackerPipeline:
    def __init__(
        self,
        *,
        tracking_dir: Path | str | None = None,
        price_loader: PriceLoader | None = None,
    ):
        self.tracking_dir = Path(tracking_dir or DEFAULT_TRACKING_DIR)
        self.price_loader = price_loader

    def record_snapshot(
        self,
        recommendation_json: Path | str,
        *,
        run_id: str | None = None,
        model_version: str = "stable-20260626-portfolio-risk-v1",
    ) -> tuple[RecommendationSnapshot, Path]:
        snapshot = snapshot_from_recommendation_json(
            recommendation_json,
            run_id=run_id,
            model_version=model_version,
        )
        path = save_snapshot(snapshot, self.tracking_dir)
        return snapshot, path

    def evaluate(
        self,
        *,
        snapshot_path: Path | str | None = None,
        snapshot: RecommendationSnapshot | None = None,
        price_csv: Path | str | None = None,
        benchmark_symbol: str | None = None,
        output_dir: Path | str | None = None,
    ) -> tuple[PerformanceSummary, Path, Path]:
        if snapshot is None:
            if snapshot_path is None:
                raise ValueError("snapshot_path or snapshot is required")
            snapshot = load_snapshot(snapshot_path)
        loader = self.price_loader
        if loader is None:
            if price_csv is None:
                raise ValueError("price_csv is required when no price_loader is configured")
            loader = CsvPriceLoader(price_csv)
        benchmark_calculator = BenchmarkCalculator(loader)
        outcome_calculator = OutcomeCalculator(loader, benchmark_calculator)
        benchmark, outcomes = outcome_calculator.evaluate_snapshot(snapshot, benchmark_symbol=benchmark_symbol)
        summary = build_summary(snapshot, outcomes, benchmark)
        directory = Path(output_dir or self.tracking_dir / "evaluations" / snapshot.run_id)
        summary_path, report_path = write_performance_outputs(summary, directory)
        return summary, summary_path, report_path

    def run(
        self,
        *,
        recommendation_json: Path | str,
        price_csv: Path | str,
        run_id: str | None = None,
        model_version: str = "stable-20260626-portfolio-risk-v1",
        benchmark_symbol: str | None = None,
        output_dir: Path | str | None = None,
    ) -> dict[str, Any]:
        snapshot, snapshot_path = self.record_snapshot(
            recommendation_json,
            run_id=run_id,
            model_version=model_version,
        )
        summary, summary_path, report_path = self.evaluate(
            snapshot=snapshot,
            price_csv=price_csv,
            benchmark_symbol=benchmark_symbol,
            output_dir=output_dir,
        )
        return {
            "performance_tracker": "complete",
            "snapshot_path": str(snapshot_path),
            "summary_path": str(summary_path),
            "report_path": str(report_path),
            "snapshots_loaded": 1,
            "symbols_evaluated": summary.evaluated_recommendations,
            "missing_price_data": summary.missing_price_data,
            "summary_generated": summary_path.exists(),
            "report_generated": report_path.exists(),
            "summary": summary_to_dict(summary),
        }
