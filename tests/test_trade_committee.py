import pytest

from tradingagents.recommender.market_context_router import build_market_context
from tradingagents.recommender.research_planner import plan_research
from tradingagents.recommender.schemas import Candidate, Recommendation
from tradingagents.recommender.trade_committee import (
    CommitteeDecision,
    CommitteeOpinion,
    TradeParameterCommittee,
    select_committee_members,
)


@pytest.mark.unit
def test_trade_committee_members_skip_crypto_specialists_for_a_share():
    context = build_market_context(
        market="cn",
        research_mode="stock_pick",
        horizon="short",
        universe="600519.SS,300750.SZ",
    )
    members = select_committee_members(context, plan_research(context))

    assert "market_analyst" in members
    assert "capital_flow_analyst" in members
    assert "factor_researcher" in members
    assert "strategy_backtester" in members
    assert "trader" in members
    assert "risk_manager" in members
    assert "onchain_stablecoin_flow_analyst" not in members
    assert "liquidation_microstructure_analyst" not in members


@pytest.mark.unit
def test_trade_committee_members_include_crypto_specialists_when_data_exists():
    context = build_market_context(
        market="crypto",
        research_mode="stock_pick",
        horizon="short",
        universe="BTC-USD,ETH-USD",
        data_available={
            "onchain_data": True,
            "stablecoin_flow": True,
            "open_interest": True,
            "funding_rate": True,
            "liquidation_heatmap": True,
        },
    )
    members = select_committee_members(context, plan_research(context))

    assert "onchain_stablecoin_flow_analyst" in members
    assert "liquidation_microstructure_analyst" in members


class _BadPriceLLM:
    def with_structured_output(self, schema):
        class Bound:
            def invoke(self, prompt):
                if schema is CommitteeOpinion:
                    return CommitteeOpinion(
                        analyst="测试成员",
                        stance="支持买入",
                        support_level=98,
                        resistance_level=110,
                        preferred_entry_low=200,
                        preferred_entry_high=220,
                        stop_loss=210,
                        take_profit=240,
                        can_chase=True,
                        must_wait_pullback=False,
                        confidence="high",
                        reasoning="故意给出异常价格，测试风控兜底。",
                        invalid_conditions=["跌破异常止损"],
                    )
                return CommitteeDecision(
                    action="买入",
                    consensus="强",
                    entry_low=200,
                    entry_high=220,
                    stop_loss=210,
                    take_profit=240,
                    valid_until="2026-07-02",
                    validity_window="短线信号约有效至 2026-07-02",
                    position_adjustment="维持仓位",
                    no_trade_reason="",
                    dissenting_views=[],
                    reasoning="故意给出止损高于入场区间的异常结论。",
                )

        return Bound()


@pytest.mark.unit
def test_trade_committee_bad_model_prices_fall_back_to_quant_baseline():
    candidate = Candidate(
        symbol="AAA",
        sector="semiconductor",
        source="mock",
        last_price=100,
        momentum_score=82,
        capital_flow_score=75,
        volatility=0.20,
    )
    recommendation = Recommendation(
        rank=1,
        symbol="AAA",
        action="买入",
        position="5.0%",
        confidence=0.82,
        final_score=82,
        time_horizon="swing",
        validity_window="短线信号约有效至 2026-07-02",
        valid_until="2026-07-02",
        reference_price=100,
        entry_price_range="96.00 - 101.20",
        stop_loss_price="94.00",
        entry_plan="量化基准入场",
        stop_loss="量化基准止损",
        take_profit="量化基准止盈",
        core_reasons=[],
        main_risks=[],
        invalid_conditions=["跌破关键均线"],
    )
    context = build_market_context(market="us", research_mode="stock_pick", horizon="short", universe="AAA")
    committee = TradeParameterCommittee(quick_llm=_BadPriceLLM(), deep_llm=_BadPriceLLM(), enable_llm=True)

    warnings = committee.refine_recommendations(
        [recommendation],
        [{"candidate": candidate, "final_score": 82}],
        context=context,
        plan=plan_research(context),
        sector_report={"market_regime": "risk_on"},
        capital_flow_report={"flow_state": "inflow"},
        backtest_report={"score": 70, "valid": True},
        trade_date="2026-06-18",
        risk_level="balanced",
    )

    assert warnings
    assert recommendation.entry_price_range == "96.00 - 101.20"
    assert recommendation.stop_loss_price == "94.00"
    assert recommendation.committee_consensus.startswith("团队共识强")
    assert recommendation.price_basis["method"] == "全模型团队讨论 + 量化底线校验"
