from __future__ import annotations

from pydantic import BaseModel

from tradingagents.agents.utils.structured import get_structured_metrics, reset_structured_metrics
from tradingagents.llm_clients.structured_emulation import PromptStructuredOutputRunnable


class _Response:
    def __init__(self, content: str):
        self.content = content


class _RepairingLLM:
    def __init__(self):
        self.calls = 0

    def invoke(self, prompt, config=None, **kwargs):
        self.calls += 1
        if self.calls == 1:
            return _Response('{"name": "alpha"}')
        return _Response('{"name": "alpha", "score": 7}')


class _ExtraKeyRepairingLLM:
    def __init__(self):
        self.calls = 0

    def invoke(self, prompt, config=None, **kwargs):
        self.calls += 1
        if self.calls == 1:
            return _Response('{"name": "alpha", "score": 7, "extra": true}')
        return _Response('{"name": "alpha", "score": 7}')


class _DemoSchema(BaseModel):
    name: str
    score: int = 0


def test_prompt_structured_emulation_repairs_missing_optional_key():
    reset_structured_metrics()
    llm = _RepairingLLM()
    runnable = PromptStructuredOutputRunnable(llm, _DemoSchema, "Demo")

    result = runnable.invoke("return demo json")
    metrics = get_structured_metrics()

    assert result.name == "alpha"
    assert result.score == 7
    assert llm.calls == 2
    assert metrics["structured_emulation_attempts"] == 1
    assert metrics["structured_emulation_successes"] == 1
    assert metrics["structured_repair_attempts"] == 1
    assert metrics["structured_missing_field_repairs"] == 1
    assert metrics["structured_repair_successes"] == 1


def test_prompt_structured_emulation_repairs_extra_key():
    reset_structured_metrics()
    llm = _ExtraKeyRepairingLLM()
    runnable = PromptStructuredOutputRunnable(llm, _DemoSchema, "Demo")

    result = runnable.invoke("return demo json")
    metrics = get_structured_metrics()

    assert result.name == "alpha"
    assert result.score == 7
    assert llm.calls == 2
    assert metrics["structured_emulation_attempts"] == 1
    assert metrics["structured_emulation_successes"] == 1
    assert metrics["structured_repair_attempts"] == 1
    assert metrics["structured_extra_field_repairs"] == 1
    assert metrics["structured_repair_successes"] == 1
