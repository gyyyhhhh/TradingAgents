from __future__ import annotations

from pathlib import Path


def test_regression_suite_script_freezes_stable_benchmark():
    root = Path(__file__).resolve().parents[1]
    script = (root / "scripts" / "run_regression_suite.ps1").read_text(encoding="utf-8")

    assert "run_validation_goal.ps1" in script
    assert "recommender-afml-schema-v1" in script
    assert "regression_summary.json" in script
    assert "llm_health_exit" in script
    assert "llm_health_log" in script
    assert "NVDA,MSFT,TSLA" in script
    assert "SPY,QQQ,SOXL" in script
    assert "AMZN,PG,CAT" in script
    assert "action_drift_rate" in script
    assert "fallback_rate" in script
    assert "structured_failures" in script
    assert "structured_missing_field_failures" in script
    assert "structured_repair_failures" in script
    assert "[int]$MaxMissingFieldIssues = 3" in script
    assert "timeout_events" in script
    assert "[int]$ModeTimeoutSeconds = 600" in script
