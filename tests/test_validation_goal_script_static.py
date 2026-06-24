from __future__ import annotations

from pathlib import Path


def test_validation_goal_script_runs_required_steps():
    root = Path(__file__).resolve().parents[1]
    script = (root / "scripts" / "run_validation_goal.ps1").read_text(encoding="utf-8")

    assert "pytest" in script
    assert "scripts\\run_schema_mode_matrix.py" in script
    assert "scripts\\audit_validation_goal.py" in script
    assert "validation_goal_summary.json" in script
