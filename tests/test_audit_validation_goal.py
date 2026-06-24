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
