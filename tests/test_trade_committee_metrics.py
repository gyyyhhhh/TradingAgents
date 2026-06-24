from __future__ import annotations

import pytest

from tradingagents.agents.utils.structured import get_structured_metrics, reset_structured_metrics
from tradingagents.recommender.trade_committee import CommitteeOpinion, _invoke_structured_runnable


class _SuccessfulStructured:
    def invoke(self, prompt):
        return {"ok": True}


class _FailingStructured:
    def invoke(self, prompt):
        raise ValueError("missing fields: action")


class _IncompleteDictStructured:
    def invoke(self, prompt):
        return {"analyst": "测试成员"}


def test_trade_committee_structured_success_metrics():
    reset_structured_metrics()

    result = _invoke_structured_runnable(_SuccessfulStructured(), "prompt", "测试委员会")
    metrics = get_structured_metrics()

    assert result == {"ok": True}
    assert metrics["structured_attempts"] == 1
    assert metrics["structured_successes"] == 1


def test_trade_committee_structured_failure_metrics():
    reset_structured_metrics()

    with pytest.raises(ValueError):
        _invoke_structured_runnable(_FailingStructured(), "prompt", "测试委员会")
    metrics = get_structured_metrics()

    assert metrics["structured_attempts"] == 1
    assert metrics["structured_failures"] == 1
    assert metrics["structured_missing_field_failures"] == 1


def test_trade_committee_structured_conversion_failure_is_not_success():
    reset_structured_metrics()

    with pytest.raises(Exception):
        _invoke_structured_runnable(_IncompleteDictStructured(), "prompt", "测试委员会", CommitteeOpinion)
    metrics = get_structured_metrics()

    assert metrics["structured_attempts"] == 1
    assert metrics["structured_successes"] == 0
    assert metrics["structured_failures"] == 1
    assert metrics["structured_missing_field_failures"] >= 1
