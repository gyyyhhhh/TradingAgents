from __future__ import annotations

import json

from scripts.audit_validation_goal import audit


def test_audit_validation_goal_does_not_mark_timeout_matrix_complete(tmp_path):
    matrix = tmp_path / "matrix_summary.json"
    matrix.write_text(
        json.dumps(
            {
                "groups": [
                    {"group": "us_growth"},
                    {"group": "etf_beta"},
                    {"group": "style_mix"},
                ],
                "totals": {
                    "mode_runs": 6,
                    "ok_mode_runs": 0,
                    "timeout_mode_runs": 6,
                    "report_completion_rate": 0.0,
                    "total_tokens": 123,
                    "average_mode_elapsed_seconds": 60.0,
                    "timeout_events": 6,
                    "structured_failures": 0,
                    "fallback_used": 0,
                },
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    payload = audit(matrix)

    assert not payload["complete"]
    assert payload["requirements"]["real_api_small_sample"]["status"] == "partial"
    assert "real_api_small_sample" in payload["blocking_evidence"]


def test_audit_validation_goal_marks_compact_quality_complete_with_full_metrics(tmp_path):
    matrix = tmp_path / "matrix_summary.json"
    matrix.write_text(
        json.dumps(
            {
                "groups": [
                    {"group": "us_growth"},
                    {"group": "etf_beta"},
                    {"group": "style_mix"},
                ],
                "totals": {
                    "mode_runs": 6,
                    "ok_mode_runs": 6,
                    "timeout_mode_runs": 0,
                    "report_completion_rate": 1.0,
                    "action_common_count": 9,
                    "action_drift_rate": 0.0,
                    "structured_missing_field_issue_rate": 0.0,
                    "structured_repair_rate": 0.0,
                    "fallback_rate": 0.0,
                    "timeout_events": 0,
                    "total_tokens": 123,
                    "average_mode_elapsed_seconds": 10.0,
                    "structured_failures": 0,
                    "fallback_used": 0,
                },
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    payload = audit(matrix)

    assert payload["requirements"]["compact_schema_quality_validation"]["status"] == "complete"
    assert payload["requirements"]["real_api_small_sample"]["status"] == "complete"
    assert payload["requirements"]["external_llm_health"]["status"] == "complete"


def test_audit_validation_goal_checks_portfolio_risk_model_integration(tmp_path):
    matrix = tmp_path / "matrix_summary.json"
    matrix.write_text(
        json.dumps(
            {
                "groups": [
                    {"group": "us_growth"},
                    {"group": "etf_beta"},
                    {"group": "style_mix"},
                ],
                "totals": {
                    "mode_runs": 6,
                    "ok_mode_runs": 6,
                    "timeout_mode_runs": 0,
                    "report_completion_rate": 1.0,
                    "action_common_count": 9,
                    "action_drift_rate": 0.0,
                    "structured_missing_field_issue_rate": 0.0,
                    "structured_repair_rate": 0.0,
                    "fallback_rate": 0.0,
                    "timeout_events": 0,
                    "total_tokens": 123,
                    "average_mode_elapsed_seconds": 10.0,
                    "structured_failures": 0,
                    "fallback_used": 0,
                },
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    payload = audit(matrix)

    requirement = payload["requirements"]["portfolio_risk_models"]
    assert requirement["status"] == "complete"
    assert all(requirement["evidence"].values())


def test_audit_validation_goal_reports_llm_health_timeout(tmp_path):
    matrix = tmp_path / "matrix_summary.json"
    matrix.write_text(
        json.dumps(
            {
                "groups": [],
                "totals": {},
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    health = tmp_path / "llm_health.log"
    health.write_text(
        json.dumps(
            {
                "ok": False,
                "timeout": True,
                "elapsed_seconds": 60.0,
                "timeout_seconds": 60.0,
                "error": "LLM health check timed out before the gateway returned a minimal response.",
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    payload = audit(matrix, health)

    requirement = payload["requirements"]["external_llm_health"]
    assert requirement["status"] == "partial"
    assert requirement["evidence"]["timeout"] is True
    assert "external_llm_health" in payload["blocking_evidence"]


def test_audit_validation_goal_reads_powershell_utf16_health_log(tmp_path):
    matrix = tmp_path / "matrix_summary.json"
    matrix.write_text("{}", encoding="utf-8")
    health = tmp_path / "llm_health.log"
    health.write_text(
        json.dumps(
            {
                "ok": False,
                "timeout": True,
                "elapsed_seconds": 60.0,
                "timeout_seconds": 60.0,
            },
            ensure_ascii=False,
        ),
        encoding="utf-16",
    )

    payload = audit(matrix, health)

    requirement = payload["requirements"]["external_llm_health"]
    assert requirement["status"] == "partial"
    assert requirement["evidence"]["timeout"] is True
