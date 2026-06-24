from __future__ import annotations

from langchain_core.messages import AIMessage

from tradingagents.agents.analysts import market_analyst
from tradingagents.agents.analysts.market_analyst import (
    _compact_market_output,
    _is_useful_market_output,
    create_market_analyst,
)
from tradingagents.dataflows.config import set_config


class _PrefetchLLM:
    def __init__(self):
        self.bound_tools = False
        self.inputs = []

    def bind_tools(self, tools):
        self.bound_tools = True
        raise AssertionError("prefetch path should not bind tools")

    def invoke(self, value):
        self.inputs.append(value)
        return AIMessage(content="prefetched market report")

    def __call__(self, value):
        return self.invoke(value)


class _LegacyLLM:
    def __init__(self):
        self.bound_tools = False

    def bind_tools(self, tools):
        self.bound_tools = True
        return self

    def invoke(self, value):
        return AIMessage(content="legacy market report")

    def __call__(self, value):
        return self.invoke(value)


def _state():
    return {
        "company_of_interest": "NVDA",
        "trade_date": "2026-06-18",
        "asset_type": "stock",
        "instrument_context": "The instrument to analyze is `NVDA`.",
        "messages": [],
    }


def test_market_prefetch_path_avoids_tool_binding(monkeypatch):
    set_config({"market_prefetch_enabled": True})
    monkeypatch.setattr(
        market_analyst,
        "_build_prefetched_market_block",
        lambda ticker, curr_date: ("verified snapshot and indicators", True),
    )
    llm = _PrefetchLLM()

    result = create_market_analyst(llm)(_state())

    assert result["market_report"] == "prefetched market report"
    assert not llm.bound_tools
    assert "prefetched_market_data" in str(llm.inputs[0])


def test_market_prefetch_falls_back_to_legacy_tools_when_data_insufficient(monkeypatch):
    set_config({"market_prefetch_enabled": True})
    monkeypatch.setattr(
        market_analyst,
        "_build_prefetched_market_block",
        lambda ticker, curr_date: ("<unavailable>", False),
    )
    llm = _LegacyLLM()

    result = create_market_analyst(llm)(_state())

    assert result["market_report"] == "legacy market report"
    assert llm.bound_tools


def test_compact_market_output_keeps_latest_rows():
    text = "\n".join(f"2026-01-{index:02d},close={index}" for index in range(1, 80))

    compact = _compact_market_output(text, max_chars=500)

    assert "middle rows omitted" in compact
    assert "2026-01-79,close=79" in compact
    assert "2026-01-01,close=1" not in compact


def test_compact_market_output_respects_max_chars():
    text = "\n".join(f"row-{index}" for index in range(200))

    compact = _compact_market_output(text, max_chars=160)

    assert len(compact) <= 160


def test_prefetch_usefulness_rejects_error_text():
    assert _is_useful_market_output("date,close\n2026-06-18,100")
    assert not _is_useful_market_output("Error getting data: Too Many Requests")
    assert not _is_useful_market_output("暂无数据")
