from __future__ import annotations

import argparse
import json
import sys
from collections import defaultdict
from datetime import datetime
from pathlib import Path
from statistics import mean
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))


def _read_json(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8-sig"))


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


def _confidence_bucket(confidence: float | None) -> str:
    if confidence is None:
        return "unknown"
    if confidence >= 0.75:
        return "0.75+"
    if confidence >= 0.5:
        return "0.50-0.74"
    return "<0.50"


def _group_summary(rows: list[dict[str, Any]]) -> dict[str, Any]:
    evaluated = [row for row in rows if not row.get("missing_price_data")]
    return {
        "count": len(rows),
        "evaluated": len(evaluated),
        "win_rate_5d": _rate([_positive(row.get("excess_return_5d")) for row in evaluated]),
        "win_rate_20d": _rate([row.get("outperformed_benchmark") for row in evaluated]),
        "avg_return_5d": _avg([row.get("return_5d") for row in evaluated]),
        "avg_return_20d": _avg([row.get("return_20d") for row in evaluated]),
        "avg_excess_return_20d": _avg([row.get("excess_return_20d") for row in evaluated]),
        "avg_max_adverse_excursion": _avg([row.get("max_adverse_excursion") for row in evaluated]),
        "stop_loss_hit_rate": _rate([row.get("stop_loss_hit") for row in evaluated]),
        "take_profit_hit_rate": _rate([row.get("take_profit_hit") for row in evaluated]),
    }


def _positive(value: Any) -> bool | None:
    if value is None:
        return None
    return float(value) > 0


def _position_weighted_return(rows: list[dict[str, Any]]) -> float | None:
    weighted = []
    weights = []
    for row in rows:
        value = row.get("return_20d")
        weight = row.get("recommended_position")
        if value is None or weight is None:
            continue
        weighted.append(float(value) * abs(float(weight)))
        weights.append(abs(float(weight)))
    if not weights or sum(weights) == 0:
        return None
    return round(sum(weighted) / sum(weights), 6)


def _group_metric(groups: dict[str, dict[str, Any]], group: str, metric: str) -> float | None:
    value = (groups.get(group) or {}).get(metric)
    return float(value) if value is not None else None


def _spread(left: float | None, right: float | None) -> float | None:
    if left is None or right is None:
        return None
    return round(left - right, 6)


def _afml_gate_label(row: dict[str, Any]) -> str:
    return "afml_gated" if row.get("afml_gate_active") else "not_gated"


def _portfolio_scaled_label(row: dict[str, Any]) -> str:
    return "portfolio_scaled" if row.get("portfolio_scaled") else "not_scaled"


def _monotonic_score_check(by_score_bucket: dict[str, dict[str, Any]]) -> dict[str, Any]:
    order = ["<60", "60-79", "80+"]
    values = [by_score_bucket.get(bucket, {}).get("avg_excess_return_20d") for bucket in order]
    usable = [value for value in values if value is not None]
    return {
        "bucket_order": order,
        "avg_excess_return_20d": values,
        "higher_score_better": len(usable) >= 2 and all(usable[index] <= usable[index + 1] for index in range(len(usable) - 1)),
    }


def _load_summaries(paths: list[Path]) -> list[dict[str, Any]]:
    rows = []
    for path in paths:
        payload = _read_json(path)
        payload["_source_summary"] = str(path)
        rows.append(payload)
    return rows


def _summary_paths(input_paths: list[str]) -> list[Path]:
    paths: list[Path] = []
    for raw in input_paths:
        path = Path(raw)
        if path.is_dir():
            paths.extend(sorted(path.rglob("performance_summary.json")))
        elif path.exists():
            paths.append(path)
    return sorted(set(paths))


def build_historical_summary(
    summaries: list[dict[str, Any]],
    *,
    replay_id: str,
    notes: list[str] | None = None,
) -> dict[str, Any]:
    outcomes: list[dict[str, Any]] = []
    for summary in summaries:
        for row in summary.get("outcomes") or []:
            enriched = dict(row)
            enriched["_run_id"] = summary.get("run_id")
            enriched["_market"] = summary.get("market")
            enriched["_benchmark_symbol"] = summary.get("benchmark_symbol")
            enriched["_source_summary"] = summary.get("_source_summary")
            outcomes.append(enriched)
    evaluated = [row for row in outcomes if not row.get("missing_price_data")]

    groups: dict[str, defaultdict[str, list[dict[str, Any]]]] = {
        "by_action": defaultdict(list),
        "by_score_bucket": defaultdict(list),
        "by_confidence_bucket": defaultdict(list),
        "by_sector": defaultdict(list),
        "by_market": defaultdict(list),
        "by_afml_gate": defaultdict(list),
        "by_portfolio_scaled": defaultdict(list),
    }
    for row in outcomes:
        groups["by_action"][str(row.get("action") or "unknown").upper()].append(row)
        groups["by_score_bucket"][_score_bucket(row.get("final_score"))].append(row)
        groups["by_confidence_bucket"][_confidence_bucket(row.get("confidence"))].append(row)
        groups["by_sector"][str(row.get("sector") or "unknown")].append(row)
        groups["by_market"][str(row.get("_market") or "unknown")].append(row)
        groups["by_afml_gate"][_afml_gate_label(row)].append(row)
        groups["by_portfolio_scaled"][_portfolio_scaled_label(row)].append(row)

    by_score_bucket = {key: _group_summary(value) for key, value in sorted(groups["by_score_bucket"].items())}
    by_action = {key: _group_summary(value) for key, value in sorted(groups["by_action"].items())}
    by_afml_gate = {key: _group_summary(value) for key, value in sorted(groups["by_afml_gate"].items())}
    by_portfolio_scaled = {key: _group_summary(value) for key, value in sorted(groups["by_portfolio_scaled"].items())}
    return {
        "historical_replay": "complete",
        "replay_id": replay_id,
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "source_summaries": [summary.get("_source_summary") for summary in summaries],
        "total_runs": len(summaries),
        "total_recommendations": len(outcomes),
        "evaluated_recommendations": len(evaluated),
        "missing_price_data": len(outcomes) - len(evaluated),
        "win_rate_5d": _rate([_positive(row.get("excess_return_5d")) for row in evaluated]),
        "win_rate_20d": _rate([row.get("outperformed_benchmark") for row in evaluated]),
        "avg_return_5d": _avg([row.get("return_5d") for row in evaluated]),
        "avg_return_20d": _avg([row.get("return_20d") for row in evaluated]),
        "avg_excess_return_20d": _avg([row.get("excess_return_20d") for row in evaluated]),
        "avg_max_adverse_excursion": _avg([row.get("max_adverse_excursion") for row in evaluated]),
        "stop_loss_hit_rate": _rate([row.get("stop_loss_hit") for row in evaluated]),
        "take_profit_hit_rate": _rate([row.get("take_profit_hit") for row in evaluated]),
        "position_weighted_return_20d": _position_weighted_return(evaluated),
        "by_action": by_action,
        "by_score_bucket": by_score_bucket,
        "by_confidence_bucket": {key: _group_summary(value) for key, value in sorted(groups["by_confidence_bucket"].items())},
        "by_sector": {key: _group_summary(value) for key, value in sorted(groups["by_sector"].items())},
        "by_market": {key: _group_summary(value) for key, value in sorted(groups["by_market"].items())},
        "by_afml_gate": by_afml_gate,
        "by_portfolio_scaled": by_portfolio_scaled,
        "score_calibration": _monotonic_score_check(by_score_bucket),
        "calibration_spreads": {
            "buy_minus_watch_excess_20d": _spread(
                _group_metric(by_action, "BUY", "avg_excess_return_20d"),
                _group_metric(by_action, "WATCH", "avg_excess_return_20d"),
            ),
            "high_score_minus_low_score_excess_20d": _spread(
                _group_metric(by_score_bucket, "80+", "avg_excess_return_20d"),
                _group_metric(by_score_bucket, "<60", "avg_excess_return_20d"),
            ),
            "afml_gated_minus_not_gated_excess_20d": _spread(
                _group_metric(by_afml_gate, "afml_gated", "avg_excess_return_20d"),
                _group_metric(by_afml_gate, "not_gated", "avg_excess_return_20d"),
            ),
            "portfolio_scaled_minus_not_scaled_mae": _spread(
                _group_metric(by_portfolio_scaled, "portfolio_scaled", "avg_max_adverse_excursion"),
                _group_metric(by_portfolio_scaled, "not_scaled", "avg_max_adverse_excursion"),
            ),
        },
        "notes": notes or [],
    }


def render_historical_report(summary: dict[str, Any]) -> str:
    lines = [
        "# 历史推荐回放评估报告",
        "",
        "本批处理报告用于评估多个历史日期上的推荐质量，仅供研究复盘，不构成投资建议。",
        "",
        f"- 回放 ID: `{summary.get('replay_id')}`",
        f"- 回放次数: `{summary.get('total_runs')}`",
        f"- 推荐总数: `{summary.get('total_recommendations')}`",
        f"- 已评估推荐数: `{summary.get('evaluated_recommendations')}`",
        f"- 缺失价格数据: `{summary.get('missing_price_data')}`",
        "",
        "## 汇总指标",
        "",
        f"- 5日胜率: `{summary.get('win_rate_5d')}`",
        f"- 20日胜率: `{summary.get('win_rate_20d')}`",
        f"- 5日平均收益: `{summary.get('avg_return_5d')}`",
        f"- 20日平均收益: `{summary.get('avg_return_20d')}`",
        f"- 20日平均超额收益: `{summary.get('avg_excess_return_20d')}`",
        f"- 平均最大不利波动: `{summary.get('avg_max_adverse_excursion')}`",
        f"- 20日仓位加权收益: `{summary.get('position_weighted_return_20d')}`",
        "",
        "## 分数校准",
        "",
        f"- 高分是否更优: `{(summary.get('score_calibration') or {}).get('higher_score_better')}`",
        f"- 分层顺序: `{(summary.get('score_calibration') or {}).get('bucket_order')}`",
        f"- 各分层20日平均超额: `{(summary.get('score_calibration') or {}).get('avg_excess_return_20d')}`",
        "",
        "## 校准价差",
        "",
        f"- BUY 减 WATCH 的20日超额差: `{(summary.get('calibration_spreads') or {}).get('buy_minus_watch_excess_20d')}`",
        f"- 高分减低分的20日超额差: `{(summary.get('calibration_spreads') or {}).get('high_score_minus_low_score_excess_20d')}`",
        f"- AFML闸门组减未闸门组的20日超额差: `{(summary.get('calibration_spreads') or {}).get('afml_gated_minus_not_gated_excess_20d')}`",
        f"- 组合压仓组减未压仓组的最大不利波动差: `{(summary.get('calibration_spreads') or {}).get('portfolio_scaled_minus_not_scaled_mae')}`",
        "",
    ]
    for title, key in (
        ("按动作", "by_action"),
        ("按分数分层", "by_score_bucket"),
        ("按置信度分层", "by_confidence_bucket"),
        ("按行业", "by_sector"),
        ("按市场", "by_market"),
        ("按AFML闸门", "by_afml_gate"),
        ("按组合压仓", "by_portfolio_scaled"),
    ):
        lines.extend([f"## {title}", "", "| 分组 | 数量 | 已评估 | 20日胜率 | 20日平均收益 | 20日平均超额 | 平均最大不利波动 |", "|---|---:|---:|---:|---:|---:|---:|"])
        for group, data in (summary.get(key) or {}).items():
            lines.append(
                f"| {group} | {data.get('count')} | {data.get('evaluated')} | {data.get('win_rate_20d')} | {data.get('avg_return_20d')} | {data.get('avg_excess_return_20d')} | {data.get('avg_max_adverse_excursion')} |"
            )
        lines.append("")
    if summary.get("notes"):
        lines.extend(["## 备注", ""])
        lines.extend(f"- {note}" for note in summary["notes"])
    return "\n".join(lines) + "\n"


def write_historical_outputs(summary: dict[str, Any], output_dir: Path) -> tuple[Path, Path]:
    output_dir.mkdir(parents=True, exist_ok=True)
    summary_path = output_dir / "historical_replay_summary.json"
    report_path = output_dir / "historical_replay_report.md"
    summary_path.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    report_path.write_text(render_historical_report(summary), encoding="utf-8")
    return summary_path, report_path


def main() -> int:
    parser = argparse.ArgumentParser(description="聚合历史推荐回放的绩效摘要。")
    parser.add_argument("--input", nargs="+", default=[], help="performance_summary.json 文件，或包含这些文件的目录。")
    parser.add_argument("--input-dir", action="append", default=[], help="包含 performance_summary.json 的历史回放目录。")
    parser.add_argument("--output-dir", required=True)
    parser.add_argument("--replay-id", default="historical_replay")
    args = parser.parse_args()

    input_paths = [*args.input, *args.input_dir]
    if not input_paths:
        parser.error("--input 或 --input-dir 至少需要提供一个")

    paths = _summary_paths(input_paths)
    summaries = _load_summaries(paths)
    summary = build_historical_summary(
        summaries,
        replay_id=args.replay_id,
        notes=["本报告由 performance_summary.json 文件确定性聚合生成。"],
    )
    summary_path, report_path = write_historical_outputs(summary, Path(args.output_dir))
    print(json.dumps({"summary": str(summary_path), "report": str(report_path), "runs": len(summaries)}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
