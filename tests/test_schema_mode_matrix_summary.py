from __future__ import annotations

from scripts.run_schema_mode_matrix import _aggregate, _reports_complete


def test_schema_mode_matrix_aggregate_exposes_validation_rates():
    totals = _aggregate(
        [
            {
                "comparison": {
                    "action_drift_count": 1,
                    "action_common_count": 4,
                },
                "token_delta_full_minus_compact": 100,
                "compact": {
                    "ok": True,
                    "timeout": False,
                    "reports_complete": True,
                    "structured_attempts": 2,
                    "structured_successes": 2,
                    "structured_repair_attempts": 1,
                    "structured_missing_field_repairs": 1,
                    "structured_emulation_attempts": 2,
                    "missing_field_issue_count": 1,
                    "timeout_events": 0,
                },
                "full": {
                    "ok": False,
                    "timeout": True,
                    "reports_complete": False,
                    "structured_attempts": 2,
                    "structured_failures": 1,
                    "structured_emulation_attempts": 2,
                    "structured_emulation_failures": 1,
                    "missing_field_issue_count": 0,
                    "timeout_events": 1,
                },
            }
        ]
    )

    assert totals["mode_runs"] == 2
    assert totals["timeout_events"] == 1
    assert totals["structured_repair_rate"] == 0.25
    assert totals["structured_missing_field_issue_rate"] == 0.25
    assert totals["structured_emulation_failure_rate"] == 0.25
    assert totals["action_drift_rate"] == 0.25


def test_reports_complete_requires_portfolio_risk_json(tmp_path):
    markdown = tmp_path / "complete_report.md"
    docx = tmp_path / "complete_report.docx"
    json_path = tmp_path / "recommendation.json"
    portfolio = tmp_path / "portfolio_risk.json"
    for path in (markdown, docx, json_path):
        path.write_text("ok", encoding="utf-8")

    assert not _reports_complete(
        {
            "ok": True,
            "markdown": str(markdown),
            "docx": str(docx),
            "json": str(json_path),
            "portfolio_risk_json": str(portfolio),
        }
    )

    portfolio.write_text("{}", encoding="utf-8")
    assert _reports_complete(
        {
            "ok": True,
            "markdown": str(markdown),
            "docx": str(docx),
            "json": str(json_path),
            "portfolio_risk_json": str(portfolio),
        }
    )
