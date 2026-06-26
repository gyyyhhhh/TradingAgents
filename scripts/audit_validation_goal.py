from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any


PROJECT_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_MATRIX = PROJECT_ROOT / "reports" / "schema_mode_matrix_live_9x60s" / "matrix_summary.json"


def _read_text(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return ""
    except UnicodeDecodeError:
        try:
            return path.read_text(encoding="utf-16")
        except Exception:
            return path.read_text(errors="replace")


def _read_json(path: Path) -> dict[str, Any]:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return {}


def _read_json_from_log(path: Path | None) -> dict[str, Any]:
    if path is None:
        return {}
    text = _read_text(path).strip()
    if not text:
        return {}
    start = text.find("{")
    end = text.rfind("}")
    if start < 0 or end < start:
        return {}
    try:
        return json.loads(text[start : end + 1])
    except Exception:
        return {}


def _source_contains(relative_path: str, *needles: str) -> bool:
    text = _read_text(PROJECT_ROOT / relative_path)
    return all(needle in text for needle in needles)


def _status(ok: bool, *, partial: bool = False) -> str:
    if ok:
        return "complete"
    if partial:
        return "partial"
    return "missing"


def audit(matrix_summary: Path = DEFAULT_MATRIX, llm_health_log: Path | None = None) -> dict[str, Any]:
    matrix = _read_json(matrix_summary)
    llm_health = _read_json_from_log(llm_health_log)
    totals = matrix.get("totals") or {}
    groups = matrix.get("groups") or []
    changelog = _read_text(PROJECT_ROOT / "CHANGELOG_LOCAL.md")

    compact_full_present = bool(totals.get("mode_runs"))
    common_actions = int(totals.get("action_common_count") or 0)
    report_completion_rate = float(totals.get("report_completion_rate") or 0)
    compact_quality_complete = (
        compact_full_present
        and report_completion_rate >= 1.0
        and common_actions > 0
        and "structured_missing_field_issue_rate" in totals
        and "action_drift_rate" in totals
    )
    compact_quality_partial = compact_full_present and (
        "structured_missing_field_issue_rate" in totals
        or "action_drift_rate" in totals
        or "structured_repair_rate" in totals
    )

    afml_gate_files = {
        "decision_gates": _source_contains(
            "tradingagents/recommender/decision_gates.py",
            "build_backtest_gate",
            "pbo_proxy",
            "deflated_sharpe_proxy",
            "walk_forward_stability",
        ),
        "candidate_ranker": _source_contains(
            "tradingagents/recommender/candidate_ranker.py",
            "build_backtest_gate",
            "score_multiplier",
            "score_components",
            "score_penalties",
        ),
        "position_sizer": _source_contains(
            "tradingagents/recommender/position_sizer.py",
            "position_multiplier",
            "confidence_cap",
            "force_observe",
        ),
        "trade_committee": _source_contains(
            "tradingagents/recommender/trade_committee.py",
            "backtest_gate",
            "force_avoid",
            "force_observe",
        ),
        "portfolio_risk": _source_contains(
            "tradingagents/recommender/portfolio_risk.py",
            "apply_portfolio_risk_controls",
            "risk_budget",
            "sector_cap",
            "position_final",
        ),
    }
    afml_complete = all(afml_gate_files.values())

    portfolio_model_files = {
        "apm_profile": _source_contains(
            "tradingagents/recommender/portfolio_risk.py",
            "_build_apm_profile",
            "expected_information_ratio",
            "active_risk_budget",
            "transfer_coefficient",
        ),
        "hrp_targets": _source_contains(
            "tradingagents/recommender/portfolio_risk.py",
            "_hrp_targets",
            "Hierarchical Risk Parity proxy",
            "cluster_budgets",
            "proxy_correlation_matrix",
        ),
        "black_litterman": _source_contains(
            "tradingagents/recommender/portfolio_risk.py",
            "_black_litterman_targets",
            "Black-Litterman lite",
            "prior_weights",
            "view_blend",
        ),
        "systematic_trading": _source_contains(
            "tradingagents/recommender/portfolio_risk.py",
            "_systematic_caps",
            "Systematic Trading risk controls",
            "volatility_target",
            "single_name_caps",
        ),
        "risk_contributions": _source_contains(
            "tradingagents/recommender/portfolio_risk.py",
            "_risk_contributions",
            "risk_contribution",
            "model_scaled_symbols",
        ),
        "candidate_context": _source_contains(
            "tradingagents/recommender/position_sizer.py",
            "max_drawdown",
            "ret_20d",
            "ret_60d",
            "factor_score",
            "capital_flow_score",
        ),
        "report_rendering": _source_contains(
            "tradingagents/recommender/recommendation_pipeline.py",
            "APM主动管理",
            "HRP目标权重",
            "Black-Litterman融合权重",
            "风险贡献",
        ),
        "model_documentation": _source_contains(
            "docs/portfolio_risk_models.md",
            "Active Portfolio Management",
            "Hierarchical Risk Parity",
            "Black-Litterman Lite",
            "Systematic Trading Controls",
        ),
    }
    portfolio_models_complete = all(portfolio_model_files.values())

    expected_groups = {"us_growth", "etf_beta", "style_mix"}
    actual_groups = {str(row.get("group")) for row in groups}
    live_matrix_covers_samples = expected_groups.issubset(actual_groups)
    live_api_complete = bool(
        live_matrix_covers_samples
        and int(totals.get("mode_runs") or 0) >= 6
        and int(totals.get("ok_mode_runs") or 0) == int(totals.get("mode_runs") or -1)
        and report_completion_rate >= 1.0
    )
    live_api_partial = live_matrix_covers_samples and bool(totals.get("mode_runs"))
    llm_health_ok = bool(llm_health.get("ok"))
    llm_health_present = bool(llm_health)
    # Historical successful matrix summaries may not have a separate health log.
    # A complete live matrix is stronger evidence than the preflight itself.
    llm_health_complete = live_api_complete or llm_health_ok

    changelog_complete = all(
        needle in changelog
        for needle in (
            "AFML",
            "compact schema",
            "TRADINGAGENTS_STRUCTURED_SCHEMA_MODE",
            "D:\\trading agent  6.23",
        )
    )

    requirements = {
        "compact_schema_quality_validation": {
            "status": _status(compact_quality_complete, partial=compact_quality_partial),
            "evidence": {
                "matrix_summary": str(matrix_summary),
                "mode_runs": totals.get("mode_runs"),
                "report_completion_rate": totals.get("report_completion_rate"),
                "action_common_count": totals.get("action_common_count"),
                "action_drift_rate": totals.get("action_drift_rate"),
                "structured_missing_field_issue_rate": totals.get("structured_missing_field_issue_rate"),
                "structured_repair_rate": totals.get("structured_repair_rate"),
                "fallback_rate": totals.get("fallback_rate"),
                "timeout_events": totals.get("timeout_events"),
            },
            "completion_rule": "compact/full both finish complete reports with common symbols and measured missing-field/fallback/timeout/action-drift metrics",
        },
        "afml_hard_gates": {
            "status": _status(afml_complete, partial=any(afml_gate_files.values())),
            "evidence": afml_gate_files,
            "completion_rule": "AFML gate affects ranker, position sizer, trade committee, and portfolio risk controls",
        },
        "portfolio_risk_models": {
            "status": _status(portfolio_models_complete, partial=any(portfolio_model_files.values())),
            "evidence": portfolio_model_files,
            "completion_rule": "APM, HRP, Black-Litterman, and Systematic Trading controls are implemented, documented, rendered in reports, and fed by candidate context",
        },
        "real_api_small_sample": {
            "status": _status(live_api_complete, partial=live_api_partial),
            "evidence": {
                "matrix_summary": str(matrix_summary),
                "expected_groups": sorted(expected_groups),
                "actual_groups": sorted(actual_groups),
                "mode_runs": totals.get("mode_runs"),
                "ok_mode_runs": totals.get("ok_mode_runs"),
                "timeout_mode_runs": totals.get("timeout_mode_runs"),
                "total_tokens": totals.get("total_tokens"),
                "average_mode_elapsed_seconds": totals.get("average_mode_elapsed_seconds"),
                "timeout_events": totals.get("timeout_events"),
                "structured_failures": totals.get("structured_failures"),
                "fallback_used": totals.get("fallback_used"),
                "report_completion_rate": totals.get("report_completion_rate"),
            },
            "completion_rule": "3 stock + 3 ETF + 3 style sample completes compact/full with token/time/504/structured/fallback/report metrics",
        },
        "external_llm_health": {
            "status": _status(llm_health_complete, partial=llm_health_present),
            "evidence": {
                "llm_health_log": str(llm_health_log) if llm_health_log else "",
                "ok": llm_health.get("ok"),
                "timeout": llm_health.get("timeout"),
                "elapsed_seconds": llm_health.get("elapsed_seconds"),
                "timeout_seconds": llm_health.get("timeout_seconds"),
                "provider": llm_health.get("provider"),
                "model": llm_health.get("model"),
                "base_url": llm_health.get("base_url"),
                "error": llm_health.get("error"),
                "real_api_matrix_complete": live_api_complete,
            },
            "completion_rule": "minimal LLM health preflight returns before live matrix, or the live matrix itself completes successfully",
        },
        "changelog": {
            "status": _status(changelog_complete, partial=bool(changelog)),
            "evidence": {
                "path": str(PROJECT_ROOT / "CHANGELOG_LOCAL.md"),
                "contains_backup_path": "D:\\trading agent  6.23" in changelog,
                "contains_compact_schema": "compact schema" in changelog,
                "contains_afml": "AFML" in changelog,
                "contains_schema_env": "TRADINGAGENTS_STRUCTURED_SCHEMA_MODE" in changelog,
            },
            "completion_rule": "CHANGELOG_LOCAL records backup path, test results, AFML diagnostics, compact schema mode, env vars, and limitations",
        },
    }
    complete = all(item["status"] == "complete" for item in requirements.values())
    return {
        "complete": complete,
        "requirements": requirements,
        "blocking_evidence": [
            key
            for key, item in requirements.items()
            if item["status"] != "complete"
        ],
    }


def _markdown_report(payload: dict[str, Any]) -> str:
    lines = [
        "# Validation Goal Audit",
        "",
        f"- Overall complete: {payload.get('complete')}",
        "",
        "| Requirement | Status | Completion Rule |",
        "|---|---|---|",
    ]
    for key, item in (payload.get("requirements") or {}).items():
        lines.append(f"| {key} | {item.get('status')} | {item.get('completion_rule')} |")
    lines.extend(["", "## Blocking Evidence", ""])
    blocking = payload.get("blocking_evidence") or []
    if blocking:
        lines.extend(f"- {item}" for item in blocking)
    else:
        lines.append("- none")
    return "\n".join(lines) + "\n"


def main() -> int:
    parser = argparse.ArgumentParser(description="Audit whether the current validation goal is actually complete.")
    parser.add_argument("--matrix-summary", default=str(DEFAULT_MATRIX))
    parser.add_argument("--llm-health-log", default="")
    parser.add_argument("--output-json", default="")
    parser.add_argument("--output-md", default="")
    args = parser.parse_args()

    payload = audit(Path(args.matrix_summary), Path(args.llm_health_log) if args.llm_health_log else None)
    text = json.dumps(payload, ensure_ascii=False, indent=2, default=str)
    print(text)
    if args.output_json:
        Path(args.output_json).write_text(text + "\n", encoding="utf-8")
    if args.output_md:
        Path(args.output_md).write_text(_markdown_report(payload), encoding="utf-8")
    return 0 if payload.get("complete") else 1


if __name__ == "__main__":
    raise SystemExit(main())
