from __future__ import annotations

from langchain_core.messages import AIMessage

from tradingagents.agents.analysts import news_analyst
from tradingagents.agents.analysts.news_analyst import (
    _is_useful_news_output,
    create_news_analyst,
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
        return AIMessage(content="prefetched news report")

    def __call__(self, value):
        return self.invoke(value)


class _LegacyLLM:
    def __init__(self):
        self.bound_tools = False

    def bind_tools(self, tools):
        self.bound_tools = True
        return self

    def invoke(self, value):
        return AIMessage(content="legacy news report")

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


def test_news_prefetch_path_avoids_tool_binding(monkeypatch):
    set_config({"news_prefetch_enabled": True})
    monkeypatch.setattr(
        news_analyst,
        "_build_prefetched_news_block",
        lambda ticker, curr_date, config: ("verified news and macro evidence", True),
    )
    llm = _PrefetchLLM()

    result = create_news_analyst(llm)(_state())

    assert result["news_report"] == "prefetched news report"
    assert not llm.bound_tools
    assert "prefetched_news_data" in str(llm.inputs[0])


def test_news_prefetch_can_be_disabled(monkeypatch):
    set_config({"news_prefetch_enabled": False})
    monkeypatch.setattr(
        news_analyst,
        "_build_prefetched_news_block",
        lambda ticker, curr_date, config: ("should not be used", True),
    )
    llm = _LegacyLLM()

    result = create_news_analyst(llm)(_state())

    assert result["news_report"] == "legacy news report"
    assert llm.bound_tools


def test_news_usefulness_rejects_error_text():
    assert _is_useful_news_output("Source: RSSHub\nNVDA headline with timestamp")
    assert not _is_useful_news_output("NO_DATA_AVAILABLE: No news found")
    assert not _is_useful_news_output("HTTP Error 429: Too Many Requests")
    assert not _is_useful_news_output("upstream timeout")
