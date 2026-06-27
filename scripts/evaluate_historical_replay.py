from __future__ import annotations

import argparse
import json
import math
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


def _score_bucket_10pt(score: float | None) -> str:
    if score is None:
        return "unknown"
    score = max(0.0, min(100.0, float(score)))
    if score >= 90:
        return "90-100"
    if score >= 80:
        return "80-89"
    if score >= 70:
        return "70-79"
    if score >= 60:
        return "60-69"
    if score >= 50:
        return "50-59"
    return "<50"


def _confidence_bucket(confidence: float | None) -> str:
    if confidence is None:
        return "unknown"
    if confidence >= 0.75:
        return "0.75+"
    if confidence >= 0.5:
        return "0.50-0.74"
    return "<0.50"


def _score_value(row: dict[str, Any]) -> float | None:
    value = row.get("final_score")
    if value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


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


def _calibration_utility(summary: dict[str, Any]) -> float | None:
    excess = summary.get("avg_excess_return_20d")
    if excess is None:
        return None
    mae = summary.get("avg_max_adverse_excursion") or 0.0
    win_rate = summary.get("win_rate_20d")
    drawdown_penalty = abs(min(float(mae), 0.0)) * 0.25
    win_rate_bonus = ((float(win_rate) - 0.5) * 0.02) if win_rate is not None else 0.0
    return round(float(excess) - drawdown_penalty + win_rate_bonus, 6)


def _sample_quality(count: int) -> str:
    if count >= 100:
        return "strong"
    if count >= 30:
        return "usable"
    if count >= 10:
        return "thin"
    return "very_thin"


def _min_sample_for_thresholds(count: int) -> int:
    if count <= 0:
        return 0
    return min(max(3, math.ceil(count * 0.10)), count)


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


def _threshold_candidates(evaluated: list[dict[str, Any]]) -> list[dict[str, Any]]:
    min_sample = _min_sample_for_thresholds(len(evaluated))
    rows_with_scores = [row for row in evaluated if _score_value(row) is not None]
    candidates: list[dict[str, Any]] = []
    for threshold in range(50, 96, 5):
        selected = [row for row in rows_with_scores if (_score_value(row) or 0.0) >= threshold]
        summary = _group_summary(selected)
        summary.update(
            {
                "threshold": threshold,
                "rule": f"final_score >= {threshold}",
                "sample_ok": summary.get("evaluated", 0) >= min_sample,
                "min_required_sample": min_sample,
                "utility_20d": _calibration_utility(summary),
            }
        )
        candidates.append(summary)
    return candidates


def _avoid_threshold_candidates(evaluated: list[dict[str, Any]], buy_threshold: int) -> list[dict[str, Any]]:
    min_sample = _min_sample_for_thresholds(len(evaluated))
    rows_with_scores = [row for row in evaluated if _score_value(row) is not None]
    candidates: list[dict[str, Any]] = []
    for threshold in range(45, min(80, buy_threshold), 5):
        selected = [row for row in rows_with_scores if (_score_value(row) or 0.0) < threshold]
        summary = _group_summary(selected)
        weak = (
            summary.get("evaluated", 0) >= min_sample
            and (
                (summary.get("avg_excess_return_20d") is not None and summary["avg_excess_return_20d"] < 0)
                or (summary.get("win_rate_20d") is not None and summary["win_rate_20d"] < 0.45)
            )
        )
        summary.update(
            {
                "threshold": threshold,
                "rule": f"final_score < {threshold}",
                "sample_ok": summary.get("evaluated", 0) >= min_sample,
                "weak_enough_to_avoid": weak,
                "min_required_sample": min_sample,
                "utility_20d": _calibration_utility(summary),
            }
        )
        candidates.append(summary)
    return candidates


def _recommended_thresholds(evaluated: list[dict[str, Any]]) -> dict[str, Any]:
    current_policy = {"buy_threshold": 70, "watch_threshold": 55, "avoid_below": 55}
    min_sample = _min_sample_for_thresholds(len(evaluated))
    candidates = _threshold_candidates(evaluated)
    eligible = [
        item
        for item in candidates
        if item.get("sample_ok")
        and item.get("avg_excess_return_20d") is not None
        and item.get("win_rate_20d") is not None
    ]
    positive = [
        item
        for item in eligible
        if float(item.get("avg_excess_return_20d") or 0.0) > 0
        and item.get("utility_20d") is not None
        and float(item.get("utility_20d") or 0.0) > 0
    ]
    if positive:
        best = max(
            positive,
            key=lambda item: (
                item.get("utility_20d") if item.get("utility_20d") is not None else -999.0,
                item.get("win_rate_20d") or 0.0,
                item.get("threshold") or 0,
            ),
        )
        buy_threshold = int(best["threshold"])
        status = "candidate"
        reason = "历史回放中该阈值的20日超额收益和回撤惩罚后效用最好。"
    else:
        best = None
        buy_threshold = current_policy["buy_threshold"]
        status = "insufficient_evidence"
        reason = "样本不足或所有候选阈值未显示正20日超额收益，暂不建议改变现有买入阈值。"

    avoid_candidates = _avoid_threshold_candidates(evaluated, buy_threshold)
    weak_avoid = [item for item in avoid_candidates if item.get("weak_enough_to_avoid")]
    avoid_below = max((int(item["threshold"]) for item in weak_avoid), default=current_policy["avoid_below"])
    watch_threshold = max(avoid_below, min(buy_threshold - 10, buy_threshold - 15 if buy_threshold >= 75 else current_policy["watch_threshold"]))
    watch_threshold = min(watch_threshold, buy_threshold - 5)

    quality = _sample_quality(len(evaluated))
    if quality in {"very_thin", "thin"} and status == "candidate":
        status = "exploratory"
        reason += " 但样本仍偏薄，只能作为观察性建议，不能直接视为稳定参数。"

    return {
        "current_policy": current_policy,
        "buy_threshold": buy_threshold,
        "watch_threshold": watch_threshold,
        "avoid_below": min(avoid_below, watch_threshold),
        "status": status,
        "sample_quality": quality,
        "evaluated_sample": len(evaluated),
        "min_required_sample": min_sample,
        "selected_candidate": best,
        "reason": reason,
        "auto_apply": False,
    }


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
        "by_score_bucket_10pt": defaultdict(list),
        "by_confidence_bucket": defaultdict(list),
        "by_sector": defaultdict(list),
        "by_market": defaultdict(list),
        "by_afml_gate": defaultdict(list),
        "by_portfolio_scaled": defaultdict(list),
    }
    for row in outcomes:
        groups["by_action"][str(row.get("action") or "unknown").upper()].append(row)
        groups["by_score_bucket"][_score_bucket(row.get("final_score"))].append(row)
        groups["by_score_bucket_10pt"][_score_bucket_10pt(row.get("final_score"))].append(row)
        groups["by_confidence_bucket"][_confidence_bucket(row.get("confidence"))].append(row)
        groups["by_sector"][str(row.get("sector") or "unknown")].append(row)
        groups["by_market"][str(row.get("_market") or "unknown")].append(row)
        groups["by_afml_gate"][_afml_gate_label(row)].append(row)
        groups["by_portfolio_scaled"][_portfolio_scaled_label(row)].append(row)

    by_score_bucket = {key: _group_summary(value) for key, value in sorted(groups["by_score_bucket"].items())}
    by_score_bucket_10pt = {key: _group_summary(value) for key, value in sorted(groups["by_score_bucket_10pt"].items())}
    by_action = {key: _group_summary(value) for key, value in sorted(groups["by_action"].items())}
    by_afml_gate = {key: _group_summary(value) for key, value in sorted(groups["by_afml_gate"].items())}
    by_portfolio_scaled = {key: _group_summary(value) for key, value in sorted(groups["by_portfolio_scaled"].items())}
    threshold_candidates = _threshold_candidates(evaluated)
    recommended_thresholds = _recommended_thresholds(evaluated)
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
        "score_buckets": by_score_bucket_10pt,
        "by_score_bucket_10pt": by_score_bucket_10pt,
        "by_confidence_bucket": {key: _group_summary(value) for key, value in sorted(groups["by_confidence_bucket"].items())},
        "by_sector": {key: _group_summary(value) for key, value in sorted(groups["by_sector"].items())},
        "by_market": {key: _group_summary(value) for key, value in sorted(groups["by_market"].items())},
        "by_afml_gate": by_afml_gate,
        "by_portfolio_scaled": by_portfolio_scaled,
        "score_calibration": _monotonic_score_check(by_score_bucket),
        "threshold_candidates": threshold_candidates,
        "recommended_thresholds": recommended_thresholds,
        "sample_diagnostics": {
            "evaluated_sample": len(evaluated),
            "sample_quality": _sample_quality(len(evaluated)),
            "min_required_sample": _min_sample_for_thresholds(len(evaluated)),
            "warning": (
                "样本偏少，阈值结果只适合观察，不适合直接改默认策略。"
                if _sample_quality(len(evaluated)) in {"very_thin", "thin"}
                else ""
            ),
        },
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
        "## 阈值建议",
        "",
        f"- 建议买入阈值: `{(summary.get('recommended_thresholds') or {}).get('buy_threshold')}`",
        f"- 建议观察阈值: `{(summary.get('recommended_thresholds') or {}).get('watch_threshold')}`",
        f"- 低于该分数回避: `{(summary.get('recommended_thresholds') or {}).get('avoid_below')}`",
        f"- 建议状态: `{(summary.get('recommended_thresholds') or {}).get('status')}`",
        f"- 样本质量: `{(summary.get('sample_diagnostics') or {}).get('sample_quality')}`",
        f"- 说明: {(summary.get('recommended_thresholds') or {}).get('reason')}",
        "",
        "## 校准价差",
        "",
        f"- BUY 减 WATCH 的20日超额差: `{(summary.get('calibration_spreads') or {}).get('buy_minus_watch_excess_20d')}`",
        f"- 高分减低分的20日超额差: `{(summary.get('calibration_spreads') or {}).get('high_score_minus_low_score_excess_20d')}`",
        f"- AFML闸门组减未闸门组的20日超额差: `{(summary.get('calibration_spreads') or {}).get('afml_gated_minus_not_gated_excess_20d')}`",
        f"- 组合压仓组减未压仓组的最大不利波动差: `{(summary.get('calibration_spreads') or {}).get('portfolio_scaled_minus_not_scaled_mae')}`",
        "",
    ]
    threshold_rows = sorted(
        summary.get("threshold_candidates") or [],
        key=lambda item: (
            item.get("sample_ok") is True,
            item.get("utility_20d") if item.get("utility_20d") is not None else -999.0,
            item.get("threshold") or 0,
        ),
        reverse=True,
    )[:8]
    if threshold_rows:
        lines.extend(
            [
                "## 阈值候选",
                "",
                "| 阈值 | 样本 | 样本足够 | 20日胜率 | 20日平均超额 | 平均最大不利波动 | 效用 |",
                "|---:|---:|---|---:|---:|---:|---:|",
            ]
        )
        for item in threshold_rows:
            lines.append(
                f"| {item.get('threshold')} | {item.get('evaluated')} | {item.get('sample_ok')} | "
                f"{item.get('win_rate_20d')} | {item.get('avg_excess_return_20d')} | "
                f"{item.get('avg_max_adverse_excursion')} | {item.get('utility_20d')} |"
            )
        lines.append("")
    for title, key in (
        ("按动作", "by_action"),
        ("按分数分层", "by_score_bucket"),
        ("按10分分数桶", "by_score_bucket_10pt"),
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
