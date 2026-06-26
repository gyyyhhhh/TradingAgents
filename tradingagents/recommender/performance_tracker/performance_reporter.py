from __future__ import annotations

from collections import defaultdict
from pathlib import Path
from statistics import mean
from typing import Any

from .schemas import PerformanceSummary, RecommendationOutcome, RecommendationSnapshot
from .serialization import model_to_dict, write_json


def _avg(values: list[float | None]) -> float | None:
    usable = [value for value in values if value is not None]
    return round(mean(usable), 6) if usable else None


def _rate(values: list[bool | None]) -> float | None:
    usable = [value for value in values if value is not None]
    return round(sum(1 for value in usable if value) / len(usable), 6) if usable else None


def _score_bucket(score: float | None) -> str:
    if score is None:
        return "unknown"
    if score >= 80:
        return "80+"
    if score >= 60:
        return "60-79"
    return "<60"


def _group_summary(rows: list[RecommendationOutcome]) -> dict[str, Any]:
    return {
        "count": len(rows),
        "evaluated": sum(1 for row in rows if not row.missing_price_data),
        "win_rate_20d": _rate([row.outperformed_benchmark for row in rows]),
        "avg_return_5d": _avg([row.return_5d for row in rows]),
        "avg_return_20d": _avg([row.return_20d for row in rows]),
        "avg_excess_return_20d": _avg([row.excess_return_20d for row in rows]),
        "stop_loss_hit_rate": _rate([row.stop_loss_hit for row in rows if not row.missing_price_data]),
    }


def build_summary(
    snapshot: RecommendationSnapshot,
    outcomes: list[RecommendationOutcome],
    benchmark_symbol: str,
) -> PerformanceSummary:
    evaluated = [row for row in outcomes if not row.missing_price_data]
    by_action: dict[str, list[RecommendationOutcome]] = defaultdict(list)
    by_score_bucket: dict[str, list[RecommendationOutcome]] = defaultdict(list)
    by_sector: dict[str, list[RecommendationOutcome]] = defaultdict(list)
    for row in outcomes:
        by_action[row.action.upper()].append(row)
        by_score_bucket[_score_bucket(row.final_score)].append(row)
        by_sector[row.sector or "unknown"].append(row)
    return PerformanceSummary(
        run_id=snapshot.run_id,
        trade_date=snapshot.trade_date,
        market=snapshot.market,
        benchmark_symbol=benchmark_symbol,
        total_recommendations=len(outcomes),
        evaluated_recommendations=len(evaluated),
        missing_price_data=len(outcomes) - len(evaluated),
        win_rate_5d=_rate([row.excess_return_5d is not None and row.excess_return_5d > 0 for row in evaluated]),
        win_rate_20d=_rate([row.outperformed_benchmark for row in evaluated]),
        avg_return_5d=_avg([row.return_5d for row in evaluated]),
        avg_return_20d=_avg([row.return_20d for row in evaluated]),
        avg_excess_return_20d=_avg([row.excess_return_20d for row in evaluated]),
        stop_loss_hit_rate=_rate([row.stop_loss_hit for row in evaluated]),
        take_profit_hit_rate=_rate([row.take_profit_hit for row in evaluated]),
        by_action={key: _group_summary(value) for key, value in sorted(by_action.items())},
        by_score_bucket={key: _group_summary(value) for key, value in sorted(by_score_bucket.items())},
        by_sector={key: _group_summary(value) for key, value in sorted(by_sector.items())},
        outcomes=outcomes,
    )


def render_markdown(summary: PerformanceSummary) -> str:
    lines = [
        "# Recommendation Performance Report",
        "",
        "This report evaluates historical recommendation outcomes. It is for research review only and is not investment advice.",
        "",
        f"- Run ID: `{summary.run_id}`",
        f"- Trade date: `{summary.trade_date}`",
        f"- Market: `{summary.market}`",
        f"- Benchmark: `{summary.benchmark_symbol}`",
        f"- Total recommendations: `{summary.total_recommendations}`",
        f"- Evaluated recommendations: `{summary.evaluated_recommendations}`",
        f"- Missing price data: `{summary.missing_price_data}`",
        "",
        "## Summary Metrics",
        "",
        f"- Win rate 5d: `{summary.win_rate_5d}`",
        f"- Win rate 20d: `{summary.win_rate_20d}`",
        f"- Avg return 5d: `{summary.avg_return_5d}`",
        f"- Avg return 20d: `{summary.avg_return_20d}`",
        f"- Avg excess return 20d: `{summary.avg_excess_return_20d}`",
        f"- Stop loss hit rate: `{summary.stop_loss_hit_rate}`",
        f"- Take profit hit rate: `{summary.take_profit_hit_rate}`",
        "",
        "## Outcomes",
        "",
        "| Symbol | Action | Score | Return 5d | Return 20d | Excess 20d | Beat Benchmark | Stop | Target |",
        "|---|---|---:|---:|---:|---:|---|---|---|",
    ]
    for row in summary.outcomes:
        lines.append(
            "| {symbol} | {action} | {score} | {r5} | {r20} | {ex20} | {beat} | {stop} | {target} |".format(
                symbol=row.symbol,
                action=row.action,
                score="" if row.final_score is None else round(row.final_score, 3),
                r5="" if row.return_5d is None else round(row.return_5d, 6),
                r20="" if row.return_20d is None else round(row.return_20d, 6),
                ex20="" if row.excess_return_20d is None else round(row.excess_return_20d, 6),
                beat="" if row.outperformed_benchmark is None else row.outperformed_benchmark,
                stop=row.stop_loss_hit,
                target=row.take_profit_hit,
            )
        )
    lines.extend(["", "## Grouped Metrics", ""])
    for title, groups in (
        ("By Action", summary.by_action),
        ("By Score Bucket", summary.by_score_bucket),
        ("By Sector", summary.by_sector),
    ):
        lines.extend([f"### {title}", "", "| Group | Count | Evaluated | Win 20d | Avg Return 20d | Avg Excess 20d |", "|---|---:|---:|---:|---:|---:|"])
        for key, data in groups.items():
            lines.append(
                f"| {key} | {data.get('count')} | {data.get('evaluated')} | {data.get('win_rate_20d')} | {data.get('avg_return_20d')} | {data.get('avg_excess_return_20d')} |"
            )
        lines.append("")
    return "\n".join(lines)


def write_performance_outputs(summary: PerformanceSummary, output_dir: Path | str) -> tuple[Path, Path]:
    directory = Path(output_dir)
    summary_path = write_json(directory / "performance_summary.json", summary)
    report_path = directory / "performance_report.md"
    report_path.write_text(render_markdown(summary), encoding="utf-8")
    return summary_path, report_path


def summary_to_dict(summary: PerformanceSummary) -> dict[str, Any]:
    return model_to_dict(summary)
