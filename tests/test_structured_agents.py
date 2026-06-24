"""Tests for structured-output agents (Trader, Research Manager, Sentiment Analyst).

The Portfolio Manager has its own coverage in tests/test_memory_log.py
(which exercises the full memory-log → PM injection cycle).  This file
covers the parallel schemas, render functions, and graceful-fallback
behavior we added for the Trader, Research Manager, and Sentiment Analyst
so they share the same deterministic output shape.
"""

from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from pydantic import ValidationError

from tradingagents.agents.analysts.sentiment_analyst import create_sentiment_analyst
from tradingagents.agents.managers.research_manager import create_research_manager
from tradingagents.agents.schemas import (
    PortfolioRating,
    ResearchPlan,
    SentimentBand,
    SentimentReport,
    TraderAction,
    TraderProposal,
    render_research_plan,
    render_sentiment_report,
    render_trader_proposal,
)
from tradingagents.agents.trader.trader import create_trader
from tradingagents.agents.utils.structured import (
    get_structured_metrics,
    invoke_structured_or_freetext,
    reset_structured_metrics,
)
from tradingagents.llm_clients.structured_emulation import (
    PromptStructuredOutputRunnable,
    _schema_contract,
    _schema_json,
)
from tradingagents.llm_clients.openai_client import (
    DeepSeekChatOpenAI,
    OpenAIClient,
    OpenAICompatibleChatOpenAI,
    _invoke_with_transient_retries,
    is_transient_llm_error,
)
from scripts.compare_structured_schema_modes import (
    _summarize_llm_events,
    _summarize_node_events,
    _summarize_structured_metrics,
)
from scripts.run_schema_mode_matrix import _aggregate


@pytest.fixture(autouse=True)
def _stub_external_sentiment_sources(monkeypatch):
    from tradingagents.agents.analysts import sentiment_analyst as sentiment_module

    monkeypatch.setattr(
        sentiment_module,
        "get_news",
        SimpleNamespace(func=lambda *_args, **_kwargs: "stubbed news block"),
    )
    monkeypatch.setattr(
        sentiment_module,
        "fetch_stocktwits_messages",
        lambda *_args, **_kwargs: "stubbed stocktwits block",
    )
    monkeypatch.setattr(
        sentiment_module,
        "fetch_reddit_posts",
        lambda *_args, **_kwargs: "stubbed reddit block",
    )


# ---------------------------------------------------------------------------
# Render functions
# ---------------------------------------------------------------------------


@pytest.mark.unit
class TestRenderTraderProposal:
    def test_minimal_required_fields(self):
        p = TraderProposal(action=TraderAction.HOLD, reasoning="Balanced setup; no edge.")
        md = render_trader_proposal(p)
        assert "**Action**: Hold" in md
        assert "**Reasoning**: Balanced setup; no edge." in md
        # The trailing FINAL TRANSACTION PROPOSAL line is preserved for the
        # analyst stop-signal text and any external code that greps for it.
        assert "FINAL TRANSACTION PROPOSAL: **HOLD**" in md

    def test_optional_fields_included_when_present(self):
        p = TraderProposal(
            action=TraderAction.BUY,
            reasoning="Strong technicals + fundamentals.",
            entry_price=189.5,
            stop_loss=178.0,
            position_sizing="6% of portfolio",
        )
        md = render_trader_proposal(p)
        assert "**Action**: Buy" in md
        assert "**Entry Price**: 189.5" in md
        assert "**Stop Loss**: 178.0" in md
        assert "**Position Sizing**: 6% of portfolio" in md
        assert "FINAL TRANSACTION PROPOSAL: **BUY**" in md

    def test_optional_fields_omitted_when_absent(self):
        p = TraderProposal(action=TraderAction.SELL, reasoning="Guidance cut.")
        md = render_trader_proposal(p)
        assert "Entry Price" not in md
        assert "Stop Loss" not in md
        assert "Position Sizing" not in md
        assert "FINAL TRANSACTION PROPOSAL: **SELL**" in md


@pytest.mark.unit
class TestRenderResearchPlan:
    def test_required_fields(self):
        p = ResearchPlan(
            recommendation=PortfolioRating.OVERWEIGHT,
            rationale="Bull case carried; tailwinds intact.",
            strategic_actions="Build position over two weeks; cap at 5%.",
        )
        md = render_research_plan(p)
        assert "**Recommendation**: Overweight" in md
        assert "**Rationale**: Bull case carried" in md
        assert "**Strategic Actions**: Build position" in md

    def test_all_5_tier_ratings_render(self):
        for rating in PortfolioRating:
            p = ResearchPlan(
                recommendation=rating,
                rationale="r",
                strategic_actions="s",
            )
            md = render_research_plan(p)
            assert f"**Recommendation**: {rating.value}" in md


# ---------------------------------------------------------------------------
# Trader agent: structured happy path + fallback
# ---------------------------------------------------------------------------


def _make_trader_state():
    return {
        "company_of_interest": "NVDA",
        "investment_plan": "**Recommendation**: Buy\n**Rationale**: ...\n**Strategic Actions**: ...",
    }


def _structured_trader_llm(captured: dict, proposal: TraderProposal | None = None):
    """Build a MagicMock LLM whose with_structured_output binding captures the
    prompt and returns a real TraderProposal so render_trader_proposal works.
    """
    if proposal is None:
        proposal = TraderProposal(
            action=TraderAction.BUY,
            reasoning="Strong setup.",
        )
    structured = MagicMock()
    structured.invoke.side_effect = lambda prompt: (
        captured.__setitem__("prompt", prompt) or proposal
    )
    llm = MagicMock()
    llm.with_structured_output.return_value = structured
    return llm


@pytest.mark.unit
class TestTraderAgent:
    def test_structured_path_produces_rendered_markdown(self):
        captured = {}
        proposal = TraderProposal(
            action=TraderAction.BUY,
            reasoning="AI capex cycle intact; institutional flows constructive.",
            entry_price=189.5,
            stop_loss=178.0,
            position_sizing="6% of portfolio",
        )
        llm = _structured_trader_llm(captured, proposal)
        trader = create_trader(llm)
        result = trader(_make_trader_state())
        plan = result["trader_investment_plan"]
        assert "**Action**: Buy" in plan
        assert "**Entry Price**: 189.5" in plan
        assert "FINAL TRANSACTION PROPOSAL: **BUY**" in plan
        # The same rendered markdown is also added to messages for downstream agents.
        assert plan in result["messages"][0].content

    def test_prompt_includes_investment_plan(self):
        captured = {}
        llm = _structured_trader_llm(captured)
        trader = create_trader(llm)
        trader(_make_trader_state())
        # The investment plan is in the user message of the captured prompt.
        prompt = captured["prompt"]
        assert any("Proposed Investment Plan" in m["content"] for m in prompt)

    def test_falls_back_to_freetext_when_structured_unavailable(self):
        plain_response = (
            "**Action**: Sell\n\nGuidance cut hits margins.\n\n"
            "FINAL TRANSACTION PROPOSAL: **SELL**"
        )
        llm = MagicMock()
        llm.with_structured_output.side_effect = NotImplementedError("provider unsupported")
        llm.invoke.return_value = MagicMock(content=plain_response)
        trader = create_trader(llm)
        result = trader(_make_trader_state())
        assert result["trader_investment_plan"] == plain_response

    def test_openai_compatible_gateway_emulates_structured_output(self):
        llm = OpenAIClient(
            "gpt-5.4-mini",
            base_url="https://example.test/v1",
            provider="openai-compatible",
            api_key="sk-test",
        ).get_llm()

        structured = llm.with_structured_output(TraderProposal)
        structured.llm = MagicMock()
        structured.llm.invoke.return_value = MagicMock(
            content=(
                '{"action":"Buy","reasoning":"JSON path works through relay",'
                '"entry_price":null,"stop_loss":null,"position_sizing":null}'
            )
        )

        result = structured.invoke("Build a trading plan.")

        assert result.action == TraderAction.BUY
        assert result.reasoning == "JSON path works through relay"

    def test_openai_compatible_gateway_uses_compact_schema_contract(self, monkeypatch):
        monkeypatch.delenv("TRADINGAGENTS_STRUCTURED_SCHEMA_MODE", raising=False)
        llm = OpenAIClient(
            "gpt-5.4-mini",
            base_url="https://example.test/v1",
            provider="openai-compatible",
            api_key="sk-test",
        ).get_llm()

        structured = llm.with_structured_output(SentimentReport)

        assert isinstance(structured, PromptStructuredOutputRunnable)
        assert len(_schema_contract(SentimentReport)) < len(_schema_json(SentimentReport)) * 0.55
        assert '"overall_band"' in structured.instruction
        assert "Bullish" in structured.instruction

    def test_compact_schema_contract_can_be_overridden(self, monkeypatch):
        monkeypatch.setenv("TRADINGAGENTS_STRUCTURED_SCHEMA_MODE", "full")

        assert _schema_contract(TraderProposal) == _schema_json(TraderProposal)

    def test_plain_text_fallback_accepts_string_response(self):
        plain = MagicMock()
        plain.invoke.return_value = "plain string response"

        result = invoke_structured_or_freetext(
            None,
            plain,
            "prompt",
            render_trader_proposal,
            "Trader",
        )

        assert result == "plain string response"

    def test_structured_string_result_falls_back_to_plain_text(self):
        reset_structured_metrics()
        structured = MagicMock()
        structured.invoke.return_value = "not a pydantic object"
        plain = MagicMock()
        plain.invoke.return_value = MagicMock(content="free text recovery")

        result = invoke_structured_or_freetext(
            structured,
            plain,
            "prompt",
            render_trader_proposal,
            "Trader",
        )

        assert result == "free text recovery"
        metrics = get_structured_metrics()
        assert metrics["structured_attempts"] == 1
        assert metrics["structured_failures"] == 1
        assert metrics["free_text_successes"] == 1
        assert metrics["fallback_used"] == 1

    def test_structured_validation_failure_metrics_count_missing_fields(self, monkeypatch, tmp_path):
        metrics_file = tmp_path / "structured_metrics.jsonl"
        monkeypatch.setenv("TRADINGAGENTS_STRUCTURED_METRICS_FILE", str(metrics_file))
        reset_structured_metrics()
        structured = MagicMock()
        structured.invoke.side_effect = lambda _prompt: TraderProposal.model_validate({"reasoning": "missing action"})
        plain = MagicMock()
        plain.invoke.return_value = MagicMock(content="free text recovery")

        result = invoke_structured_or_freetext(
            structured,
            plain,
            "prompt",
            render_trader_proposal,
            "Trader",
        )

        metrics = get_structured_metrics()
        assert result == "free text recovery"
        assert metrics["structured_failures"] == 1
        assert metrics["structured_pydantic_failures"] == 1
        assert metrics["structured_missing_field_failures"] >= 1
        file_metrics = _summarize_structured_metrics(metrics_file)
        assert file_metrics["structured_failures"] == 1
        assert file_metrics["structured_pydantic_failures"] == 1
        assert file_metrics["structured_missing_field_failures"] >= 1

    def test_openai_compatible_accepts_plain_string_relay_response(self):
        llm = OpenAICompatibleChatOpenAI(
            model="gpt-5.4-mini",
            api_key="sk-test",
            base_url="https://example.test/v1",
        )

        result = llm._create_chat_result("relay returned only text")

        assert result.generations[0].message.content == "relay returned only text"

    def test_deepseek_wrapper_accepts_plain_string_relay_response(self):
        llm = DeepSeekChatOpenAI(
            model="deepseek-v4-flash",
            api_key="sk-test",
            base_url="https://example.test/v1",
        )

        result = llm._create_chat_result("relay returned only text")

        assert result.generations[0].message.content == "relay returned only text"

    def test_transient_llm_retry_recovers_from_gateway_timeout(self, monkeypatch):
        monkeypatch.setenv("TRADINGAGENTS_LLM_TRANSIENT_RETRIES", "1")
        monkeypatch.setenv("TRADINGAGENTS_LLM_TRANSIENT_BACKOFF_SECONDS", "0")
        calls = {"count": 0}

        def flaky_call():
            calls["count"] += 1
            if calls["count"] == 1:
                raise RuntimeError("Error code: 504 - gateway_timeout")
            return "ok"

        result = _invoke_with_transient_retries(flaky_call, model_name="relay-model")

        assert result == "ok"
        assert calls["count"] == 2
        assert is_transient_llm_error("Connection error.")

    def test_llm_event_summary_counts_tokens_and_open_calls(self, tmp_path):
        events = tmp_path / "llm_events.jsonl"
        events.write_text(
            "\n".join(
                [
                    '{"event":"start","run_id":"a"}',
                    '{"event":"end","run_id":"a","elapsed_seconds":2.5,"llm_output":{"token_usage":{"prompt_tokens":10,"completion_tokens":3,"total_tokens":13}}}',
                    '{"event":"start","run_id":"b"}',
                ]
            ),
            encoding="utf-8",
        )

        summary = _summarize_llm_events(events)

        assert summary["calls_started"] == 2
        assert summary["calls_completed"] == 1
        assert summary["open_calls"] == 1
        assert summary["total_tokens"] == 13
        assert summary["longest_completed_seconds"] == 2.5

    def test_node_event_summary_reports_open_and_slowest_nodes(self, tmp_path):
        events = tmp_path / "node_events.jsonl"
        events.write_text(
            "\n".join(
                [
                    '{"event":"start","run_id":"a","name":"Market Analyst"}',
                    '{"event":"end","run_id":"a","elapsed_seconds":1.5}',
                    '{"event":"start","run_id":"b","name":"Research Manager"}',
                ]
            ),
            encoding="utf-8",
        )

        summary = _summarize_node_events(events)

        assert summary["nodes_started"] == 2
        assert summary["nodes_completed"] == 1
        assert summary["open_nodes"] == 1
        assert summary["open_node_names"] == ["Research Manager"]
        assert summary["slowest_nodes"][0]["name"] == "Market Analyst"

    def test_schema_matrix_aggregate_reports_rates_and_token_delta(self):
        rows = [
            {
                "comparison": {"action_drift_count": 1},
                "token_delta_full_minus_compact": 100,
                "compact": {
                    "ok": True,
                    "timeout": False,
                    "reports_complete": True,
                    "structured_attempts": 4,
                    "structured_failures": 1,
                    "structured_pydantic_failures": 1,
                    "structured_missing_field_failures": 1,
                    "fallback_used": 1,
                    "total_tokens": 200,
                },
                "full": {
                    "ok": False,
                    "timeout": True,
                    "reports_complete": False,
                    "structured_attempts": 4,
                    "structured_failures": 0,
                    "fallback_used": 0,
                    "total_tokens": 300,
                },
            }
        ]

        totals = _aggregate(rows)

        assert totals["mode_runs"] == 2
        assert totals["timeout_mode_rate"] == 0.5
        assert totals["report_completion_rate"] == 0.5
        assert totals["structured_failure_rate"] == 0.125
        assert totals["structured_pydantic_failure_rate"] == 0.125
        assert totals["structured_missing_field_failure_rate"] == 0.125
        assert totals["fallback_rate"] == 0.125
        assert totals["token_delta_full_minus_compact"] == 100


# ---------------------------------------------------------------------------
# Research Manager agent: structured happy path + fallback
# ---------------------------------------------------------------------------


def _make_rm_state():
    return {
        "company_of_interest": "NVDA",
        "investment_debate_state": {
            "history": "Bull and bear arguments here.",
            "bull_history": "Bull says...",
            "bear_history": "Bear says...",
            "current_response": "",
            "judge_decision": "",
            "count": 1,
        },
    }


def _structured_rm_llm(captured: dict, plan: ResearchPlan | None = None):
    if plan is None:
        plan = ResearchPlan(
            recommendation=PortfolioRating.HOLD,
            rationale="Balanced view across both sides.",
            strategic_actions="Hold current position; reassess after earnings.",
        )
    structured = MagicMock()
    structured.invoke.side_effect = lambda prompt: (
        captured.__setitem__("prompt", prompt) or plan
    )
    llm = MagicMock()
    llm.with_structured_output.return_value = structured
    return llm


@pytest.mark.unit
class TestResearchManagerAgent:
    def test_structured_path_produces_rendered_markdown(self):
        captured = {}
        plan = ResearchPlan(
            recommendation=PortfolioRating.OVERWEIGHT,
            rationale="Bull case is stronger; AI tailwind intact.",
            strategic_actions="Build position gradually over two weeks.",
        )
        llm = _structured_rm_llm(captured, plan)
        rm = create_research_manager(llm)
        result = rm(_make_rm_state())
        ip = result["investment_plan"]
        assert "**Recommendation**: Overweight" in ip
        assert "**Rationale**: Bull case" in ip
        assert "**Strategic Actions**: Build position" in ip

    def test_prompt_uses_5_tier_rating_scale(self):
        """The RM prompt must list all five tiers so the schema enum matches user expectations."""
        captured = {}
        llm = _structured_rm_llm(captured)
        rm = create_research_manager(llm)
        rm(_make_rm_state())
        prompt = captured["prompt"]
        for tier in ("Buy", "Overweight", "Hold", "Underweight", "Sell"):
            assert f"**{tier}**" in prompt, f"missing {tier} in prompt"

    def test_falls_back_to_freetext_when_structured_unavailable(self):
        plain_response = "**Recommendation**: Sell\n\n**Rationale**: ...\n\n**Strategic Actions**: ..."
        llm = MagicMock()
        llm.with_structured_output.side_effect = NotImplementedError("provider unsupported")
        llm.invoke.return_value = MagicMock(content=plain_response)
        rm = create_research_manager(llm)
        result = rm(_make_rm_state())
        assert result["investment_plan"] == plain_response


# ---------------------------------------------------------------------------
# Sentiment Analyst: schema, render, structured happy path + fallback
# ---------------------------------------------------------------------------


@pytest.mark.unit
class TestRenderSentimentReport:
    def test_header_contains_band_and_score(self):
        report = SentimentReport(
            overall_band=SentimentBand.BULLISH,
            overall_score=7.2,
            confidence="high",
            narrative="Source breakdown here.",
        )
        md = render_sentiment_report(report)
        assert "**Overall Sentiment:** **Bullish**" in md
        assert "(Score: 7.2/10)" in md

    def test_header_contains_confidence(self):
        report = SentimentReport(
            overall_band=SentimentBand.NEUTRAL,
            overall_score=5.0,
            confidence="low",
            narrative="Limited data.",
        )
        assert "**Confidence:** Low" in render_sentiment_report(report)

    def test_narrative_preserved_in_output(self):
        narrative = "## Breakdown\n\nStockTwits: 70% bullish.\n\n| Signal | Direction |\n|---|---|\n| News | Neutral |"
        report = SentimentReport(
            overall_band=SentimentBand.MILDLY_BULLISH,
            overall_score=6.0,
            confidence="medium",
            narrative=narrative,
        )
        assert narrative in render_sentiment_report(report)

    def test_all_six_bands_render(self):
        for band in SentimentBand:
            report = SentimentReport(
                overall_band=band, overall_score=5.0,
                confidence="medium", narrative="n",
            )
            assert band.value in render_sentiment_report(report)

    def test_score_out_of_range_rejected(self):
        with pytest.raises(ValidationError):
            SentimentReport(
                overall_band=SentimentBand.BULLISH, overall_score=11.0,
                confidence="high", narrative="n",
            )


def _make_sentiment_state():
    return {
        "company_of_interest": "NVDA",
        "trade_date": "2026-01-15",
        "asset_type": "stock",
        "messages": [],
    }


def _structured_sentiment_llm(captured: dict, report: SentimentReport | None = None):
    """MagicMock LLM whose structured binding captures the prompt and returns
    a real SentimentReport so render_sentiment_report works."""
    if report is None:
        report = SentimentReport(
            overall_band=SentimentBand.BULLISH, overall_score=7.5,
            confidence="high",
            narrative="StockTwits 75% bullish. News constructive. Reddit upbeat.",
        )
    structured = MagicMock()
    structured.invoke.side_effect = lambda prompt: (
        captured.__setitem__("prompt", prompt) or report
    )
    llm = MagicMock()
    llm.with_structured_output.return_value = structured
    return llm


@pytest.mark.unit
class TestSentimentAnalystAgent:
    def test_structured_path_produces_rendered_markdown(self):
        captured = {}
        report = SentimentReport(
            overall_band=SentimentBand.MILDLY_BEARISH, overall_score=4.0,
            confidence="medium", narrative="Mixed signals across sources.",
        )
        analyst = create_sentiment_analyst(_structured_sentiment_llm(captured, report))
        sr = analyst(_make_sentiment_state())["sentiment_report"]
        assert "**Overall Sentiment:** **Mildly Bearish**" in sr
        assert "(Score: 4.0/10)" in sr
        assert "Mixed signals across sources." in sr

    def test_sentiment_report_also_in_messages(self):
        captured = {}
        analyst = create_sentiment_analyst(_structured_sentiment_llm(captured))
        result = analyst(_make_sentiment_state())
        assert len(result["messages"]) == 1
        assert result["sentiment_report"] == result["messages"][0].content

    def test_prompt_contains_ticker(self):
        captured = {}
        create_sentiment_analyst(_structured_sentiment_llm(captured))(_make_sentiment_state())
        assert any("NVDA" in str(m) for m in captured["prompt"])

    def test_a_share_skips_stocktwits_fetch(self, monkeypatch):
        from tradingagents.agents.analysts import sentiment_analyst as sentiment_module

        def fail_stocktwits(*_args, **_kwargs):
            raise AssertionError("StockTwits should not be queried for A-shares")

        monkeypatch.setattr(sentiment_module, "fetch_stocktwits_messages", fail_stocktwits)
        captured = {}
        state = {
            **_make_sentiment_state(),
            "company_of_interest": "688981.SS",
            "asset_type": "a_share",
        }

        create_sentiment_analyst(_structured_sentiment_llm(captured))(state)

        assert any("stocktwits skipped" in str(message).lower() for message in captured["prompt"])
        assert any("688981.SS" in str(message) for message in captured["prompt"])

    def test_falls_back_to_freetext_when_structured_unavailable(self):
        plain = "**Overall Sentiment:** **Bearish** (Score: 3.0/10)\n**Confidence:** Low\n\nLimited data."
        llm = MagicMock()
        llm.with_structured_output.side_effect = NotImplementedError("provider unsupported")
        llm.invoke.return_value = MagicMock(content=plain)
        assert create_sentiment_analyst(llm)(_make_sentiment_state())["sentiment_report"] == plain

    def test_falls_back_to_freetext_when_structured_call_fails(self):
        plain = "Fallback free-text sentiment."
        structured = MagicMock()
        structured.invoke.side_effect = ValueError("bad JSON from model")
        llm = MagicMock()
        llm.with_structured_output.return_value = structured
        llm.invoke.return_value = MagicMock(content=plain)
        assert create_sentiment_analyst(llm)(_make_sentiment_state())["sentiment_report"] == plain

    def test_returns_unavailable_report_when_structured_and_freetext_fail(self):
        structured = MagicMock()
        structured.invoke.side_effect = RuntimeError("Error code: 504 gateway_timeout")
        llm = MagicMock()
        llm.with_structured_output.return_value = structured
        llm.invoke.side_effect = TimeoutError("upstream timeout")

        report = create_sentiment_analyst(llm)(_make_sentiment_state())["sentiment_report"]

        assert "Sentiment Analyst 暂不可用" in report
        assert "NO_DATA_AVAILABLE" in report
        assert "不要编造" in report

    def test_uses_compressed_sentiment_prompt_after_structured_timeout(self, monkeypatch):
        from tradingagents.agents.analysts import sentiment_analyst as sentiment_module

        long_block = "important sentiment line\n" * 500
        monkeypatch.setattr(
            sentiment_module,
            "get_news",
            SimpleNamespace(func=lambda *_args, **_kwargs: long_block),
        )
        monkeypatch.setattr(
            sentiment_module,
            "fetch_stocktwits_messages",
            lambda *_args, **_kwargs: long_block,
        )

        structured = MagicMock()
        structured.invoke.side_effect = RuntimeError("Error code: 504 gateway_timeout")
        captured = {}

        def plain_invoke(prompt):
            captured["prompt"] = prompt
            return MagicMock(content="compressed retry worked")

        llm = MagicMock()
        llm.with_structured_output.return_value = structured
        llm.invoke.side_effect = plain_invoke

        report = create_sentiment_analyst(llm)(_make_sentiment_state())["sentiment_report"]

        assert report == "compressed retry worked"
        assert any("compressed: middle omitted" in str(message) for message in captured["prompt"])
