from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from datetime import date
from pathlib import Path
from typing import Any


PROJECT_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_GROUPS = {
    "us_growth": "NVDA,MSFT,TSLA",
    "etf_beta": "SPY,QQQ,SOXL",
    "style_mix": "AMZN,PG,CAT",
}


def _python_executable() -> str:
    return sys.executable or str(PROJECT_ROOT / ".venv" / "Scripts" / "python.exe")


def _selected_groups(value: str) -> dict[str, str]:
    if not value or value == "all":
        return DEFAULT_GROUPS.copy()
    selected: dict[str, str] = {}
    for name in [part.strip() for part in value.split(",") if part.strip()]:
        if name not in DEFAULT_GROUPS:
            raise SystemExit(f"unknown group {name!r}; available: {', '.join(DEFAULT_GROUPS)}")
        selected[name] = DEFAULT_GROUPS[name]
    return selected


def _mode_summary(comparison: dict[str, Any], mode: str) -> dict[str, Any]:
    if mode not in comparison or comparison.get(mode) is None:
        return {}
    item = comparison.get(mode) or {}
    metrics = item.get("metrics") or {}
    llm = item.get("llm_event_summary") or {}
    nodes = item.get("node_event_summary") or {}
    return {
        "ok": bool(item.get("ok")),
        "timeout": bool(item.get("timeout")),
        "elapsed_seconds": item.get("elapsed_seconds", 0),
        "structured_attempts": int(metrics.get("structured_attempts") or 0),
        "structured_successes": int(metrics.get("structured_successes") or 0),
        "structured_failures": int(metrics.get("structured_failures") or 0),
        "structured_pydantic_failures": int(metrics.get("structured_pydantic_failures") or 0),
        "structured_missing_field_failures": int(metrics.get("structured_missing_field_failures") or 0),
        "structured_timeout_failures": int(metrics.get("structured_timeout_failures") or 0),
        "structured_repair_attempts": int(metrics.get("structured_repair_attempts") or 0),
        "structured_repair_successes": int(metrics.get("structured_repair_successes") or 0),
        "structured_repair_failures": int(metrics.get("structured_repair_failures") or 0),
        "structured_emulation_attempts": int(metrics.get("structured_emulation_attempts") or 0),
        "structured_emulation_successes": int(metrics.get("structured_emulation_successes") or 0),
        "structured_emulation_failures": int(metrics.get("structured_emulation_failures") or 0),
        "structured_missing_field_repairs": int(metrics.get("structured_missing_field_repairs") or 0),
        "structured_extra_field_repairs": int(metrics.get("structured_extra_field_repairs") or 0),
        "structured_key_mismatch_repairs": int(metrics.get("structured_key_mismatch_repairs") or 0),
        "structured_json_parse_repairs": int(metrics.get("structured_json_parse_repairs") or 0),
        "structured_pydantic_repairs": int(metrics.get("structured_pydantic_repairs") or 0),
        "structured_other_repairs": int(metrics.get("structured_other_repairs") or 0),
        "fallback_used": int(metrics.get("fallback_used") or 0),
        "llm_calls_started": int(llm.get("calls_started") or 0),
        "llm_calls_completed": int(llm.get("calls_completed") or 0),
        "llm_open_calls": int(llm.get("open_calls") or 0),
        "llm_timeout_errors": int(llm.get("timeout_errors") or 0),
        "timeout_events": (
            int(metrics.get("structured_timeout_failures") or 0)
            + int(llm.get("timeout_errors") or 0)
            + (1 if item.get("timeout") else 0)
        ),
        "missing_field_issue_count": (
            int(metrics.get("structured_missing_field_failures") or 0)
            + int(metrics.get("structured_missing_field_repairs") or 0)
        ),
        "total_tokens": int(llm.get("total_tokens") or 0),
        "prompt_tokens": int(llm.get("prompt_tokens") or 0),
        "completion_tokens": int(llm.get("completion_tokens") or 0),
        "longest_completed_seconds": float(llm.get("longest_completed_seconds") or 0),
        "nodes_started": int(nodes.get("nodes_started") or 0),
        "nodes_completed": int(nodes.get("nodes_completed") or 0),
        "node_open_nodes": int(nodes.get("open_nodes") or 0),
        "node_open_names": list(nodes.get("open_node_names") or [])[:5],
        "slowest_nodes": list(nodes.get("slowest_nodes") or [])[:5],
        "reports_complete": _reports_complete(item),
        "error": item.get("error", ""),
    }


def _reports_complete(item: dict[str, Any]) -> bool:
    if not item.get("ok"):
        return False
    for key in ("markdown", "docx", "json", "portfolio_risk_json"):
        path = item.get(key)
        if not path or not Path(path).exists():
            return False
    return True


def _aggregate(rows: list[dict[str, Any]]) -> dict[str, Any]:
    totals = {
        "groups": len(rows),
        "mode_runs": 0,
        "ok_mode_runs": 0,
        "timeout_mode_runs": 0,
        "reports_complete": 0,
        "structured_failures": 0,
        "structured_attempts": 0,
        "structured_successes": 0,
        "structured_pydantic_failures": 0,
        "structured_missing_field_failures": 0,
        "structured_timeout_failures": 0,
        "structured_repair_attempts": 0,
        "structured_repair_successes": 0,
        "structured_repair_failures": 0,
        "structured_emulation_attempts": 0,
        "structured_emulation_successes": 0,
        "structured_emulation_failures": 0,
        "structured_missing_field_repairs": 0,
        "structured_extra_field_repairs": 0,
        "structured_key_mismatch_repairs": 0,
        "structured_json_parse_repairs": 0,
        "structured_pydantic_repairs": 0,
        "structured_other_repairs": 0,
        "fallback_used": 0,
        "llm_calls_started": 0,
        "llm_calls_completed": 0,
        "llm_open_calls": 0,
        "llm_timeout_errors": 0,
        "timeout_events": 0,
        "missing_field_issue_count": 0,
        "nodes_started": 0,
        "nodes_completed": 0,
        "node_open_nodes": 0,
        "total_tokens": 0,
        "prompt_tokens": 0,
        "completion_tokens": 0,
        "action_drift_count": 0,
        "action_common_count": 0,
        "token_delta_full_minus_compact": 0,
    }
    elapsed_values: list[float] = []
    for row in rows:
        comparison = row.get("comparison") or {}
        totals["action_drift_count"] += int(comparison.get("action_drift_count") or 0)
        totals["action_common_count"] += int(comparison.get("action_common_count") or len(comparison.get("common_symbols") or []))
        totals["token_delta_full_minus_compact"] += int(row.get("token_delta_full_minus_compact") or 0)
        for mode in ("compact", "full"):
            summary = row.get(mode) or {}
            if not summary:
                continue
            totals["mode_runs"] += 1
            totals["ok_mode_runs"] += 1 if summary.get("ok") else 0
            totals["timeout_mode_runs"] += 1 if summary.get("timeout") else 0
            totals["reports_complete"] += 1 if summary.get("reports_complete") else 0
            for key in (
                "structured_failures",
                "structured_attempts",
                "structured_successes",
                "structured_pydantic_failures",
                "structured_missing_field_failures",
                "structured_timeout_failures",
                "structured_repair_attempts",
                "structured_repair_successes",
                "structured_repair_failures",
                "structured_emulation_attempts",
                "structured_emulation_successes",
                "structured_emulation_failures",
                "structured_missing_field_repairs",
                "structured_extra_field_repairs",
                "structured_key_mismatch_repairs",
                "structured_json_parse_repairs",
                "structured_pydantic_repairs",
                "structured_other_repairs",
                "fallback_used",
                "llm_calls_started",
                "llm_calls_completed",
                "llm_open_calls",
                "llm_timeout_errors",
                "timeout_events",
                "missing_field_issue_count",
                "nodes_started",
                "nodes_completed",
                "node_open_nodes",
                "total_tokens",
                "prompt_tokens",
                "completion_tokens",
            ):
                totals[key] += int(summary.get(key) or 0)
            elapsed_values.append(float(summary.get("elapsed_seconds") or 0))
    totals["average_mode_elapsed_seconds"] = round(sum(elapsed_values) / len(elapsed_values), 3) if elapsed_values else 0.0
    attempts = max(int(totals["structured_attempts"]), 1)
    totals["structured_failure_rate"] = round(totals["structured_failures"] / attempts, 4)
    totals["structured_pydantic_failure_rate"] = round(totals["structured_pydantic_failures"] / attempts, 4)
    totals["structured_missing_field_failure_rate"] = round(totals["structured_missing_field_failures"] / attempts, 4)
    emulation_attempts = max(int(totals["structured_emulation_attempts"]), 1)
    repair_denominator = emulation_attempts if totals["structured_emulation_attempts"] else attempts
    totals["structured_repair_rate"] = round(totals["structured_repair_attempts"] / repair_denominator, 4)
    totals["structured_missing_field_repair_rate"] = round(totals["structured_missing_field_repairs"] / repair_denominator, 4)
    totals["structured_missing_field_issue_rate"] = round(totals["missing_field_issue_count"] / repair_denominator, 4)
    totals["structured_emulation_failure_rate"] = round(totals["structured_emulation_failures"] / emulation_attempts, 4)
    totals["fallback_rate"] = round(totals["fallback_used"] / attempts, 4)
    totals["timeout_mode_rate"] = round(totals["timeout_mode_runs"] / max(totals["mode_runs"], 1), 4)
    totals["report_completion_rate"] = round(totals["reports_complete"] / max(totals["mode_runs"], 1), 4)
    totals["action_drift_rate"] = round(totals["action_drift_count"] / max(totals["action_common_count"], 1), 4)
    return totals


def _run_group(args: argparse.Namespace, group_name: str, universe: str, output_dir: Path) -> dict[str, Any]:
    group_dir = output_dir / group_name
    group_dir.mkdir(parents=True, exist_ok=True)
    cmd = [
        _python_executable(),
        str(PROJECT_ROOT / "scripts" / "compare_structured_schema_modes.py"),
        "--market",
        args.market,
        "--universe",
        universe,
        "--trade-date",
        args.trade_date,
        "--horizon",
        args.horizon,
        "--top-k",
        str(args.top_k),
        "--risk-level",
        args.risk_level,
        "--candidate-analysis-depth",
        args.candidate_analysis_depth,
        "--research-depth",
        str(args.research_depth),
        "--modes",
        args.modes,
        "--mode-timeout-seconds",
        str(args.mode_timeout_seconds),
        "--output-dir",
        str(group_dir),
    ]
    if args.skip_core_team:
        cmd.append("--skip-core-team")

    started = time.perf_counter()
    completed = subprocess.run(
        cmd,
        cwd=str(PROJECT_ROOT),
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        env=os.environ.copy(),
        timeout=max(30.0, float(args.mode_timeout_seconds or 0) * 2 + 60),
    )
    comparison_path = group_dir / "comparison.json"
    comparison: dict[str, Any] = {}
    if comparison_path.exists():
        comparison = json.loads(comparison_path.read_text(encoding="utf-8"))
    compact_summary = _mode_summary(comparison, "compact")
    full_summary = _mode_summary(comparison, "full")
    token_delta: int | None = None
    if compact_summary and full_summary:
        token_delta = int(full_summary.get("total_tokens") or 0) - int(compact_summary.get("total_tokens") or 0)
    row = {
        "group": group_name,
        "universe": universe,
        "elapsed_seconds": round(time.perf_counter() - started, 3),
        "returncode": completed.returncode,
        "stdout": completed.stdout.strip()[-2000:],
        "stderr": completed.stderr.strip()[-4000:],
        "comparison_path": str(comparison_path),
        "comparison": comparison.get("comparison") or {},
        "compact": compact_summary,
        "full": full_summary,
        "token_delta_full_minus_compact": token_delta,
    }
    return row


def main() -> int:
    parser = argparse.ArgumentParser(description="Run compact/full structured schema validation across sample groups.")
    parser.add_argument("--groups", default="all", help="Comma-separated group names or all.")
    parser.add_argument("--market", default="us")
    parser.add_argument("--trade-date", default=date.today().isoformat())
    parser.add_argument("--horizon", default="swing")
    parser.add_argument("--top-k", type=int, default=1)
    parser.add_argument("--risk-level", default="balanced")
    parser.add_argument("--candidate-analysis-depth", default="quick", choices=["quick", "deep"])
    parser.add_argument("--research-depth", type=int, default=1)
    parser.add_argument("--modes", default="both", choices=["both", "compact", "full"])
    parser.add_argument("--mode-timeout-seconds", type=float, default=120.0)
    parser.add_argument("--skip-core-team", action="store_true")
    parser.add_argument(
        "--output-dir",
        default=str(PROJECT_ROOT / "reports" / f"schema_mode_matrix_{int(time.time())}"),
    )
    args = parser.parse_args()

    output_dir = Path(args.output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    rows: list[dict[str, Any]] = []
    for group_name, universe in _selected_groups(args.groups).items():
        row = _run_group(args, group_name, universe, output_dir)
        rows.append(row)
        (output_dir / f"{group_name}_summary.json").write_text(
            json.dumps(row, ensure_ascii=False, indent=2, default=str),
            encoding="utf-8",
        )

    payload = {
        "input": vars(args),
        "groups": rows,
        "totals": _aggregate(rows),
    }
    summary_path = output_dir / "matrix_summary.json"
    summary_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    ok = payload["totals"]["ok_mode_runs"] == payload["totals"]["mode_runs"]
    print(json.dumps({"summary": str(summary_path), "ok": ok}, ensure_ascii=False))
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
