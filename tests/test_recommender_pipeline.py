import pytest
import pandas as pd
import sys
import types

from tradingagents.recommender import stock_screener
from tradingagents.recommender.market_context_router import build_market_context
from tradingagents.recommender.recommendation_pipeline import (
    RecommendationPipeline,
    _asset_type_for_deep_research,
    render_recommendation_markdown,
)
from tradingagents.recommender.research_planner import plan_research
from tradingagents.recommender.schemas import Candidate
from tradingagents.recommender.strategy_backtester import validate_strategy


@pytest.mark.unit
def test_research_planner_skips_crypto_only_agents_for_a_share():
    context = build_market_context(
        market="cn",
        research_mode="stock_pick",
        horizon="short",
        universe="600519.SS,300750.SZ",
    )
    plan = plan_research(context)

    assert "stock_screener" in plan.selected_agents
    assert "factor_researcher" in plan.selected_agents
    assert "onchain_stablecoin_flow_analyst" not in plan.selected_agents
    assert "liquidation_microstructure_analyst" not in plan.selected_agents
    assert "非加密" in plan.skipped_agents["onchain_stablecoin_flow_analyst"]


@pytest.mark.unit
def test_research_planner_selects_crypto_specialists_only_when_data_exists():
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
    plan = plan_research(context)

    assert "onchain_stablecoin_flow_analyst" in plan.selected_agents
    assert "liquidation_microstructure_analyst" in plan.selected_agents


def _sample_ohlcv_frame() -> pd.DataFrame:
    dates = pd.date_range(end="2026-06-20", periods=80, freq="D")
    closes = pd.Series([60 + idx * 0.5 for idx in range(80)], dtype="float64")
    frame = pd.DataFrame(
        {
            "Date": dates,
            "Open": closes * 0.995,
            "High": closes * 1.01,
            "Low": closes * 0.99,
            "Close": closes,
            "Volume": [1_000_000 + idx * 1000 for idx in range(80)],
        }
    )
    frame.attrs["source"] = "mock_ohlcv"
    return frame


@pytest.mark.unit
def test_screen_stocks_updates_reference_price_with_live_quote(monkeypatch):
    frame = _sample_ohlcv_frame()

    monkeypatch.setattr(stock_screener, "load_ohlcv", lambda symbol, trade_date: frame)
    monkeypatch.setattr(
        stock_screener,
        "fetch_latest_public_quote",
        lambda symbol, trade_date: {"source": "sina_us", "price": 123.45},
    )

    candidates, warnings = stock_screener.screen_stocks(["AAA"], "2026-06-20", "short")

    assert not warnings
    assert candidates[0].last_price == 123.45
    assert candidates[0].source == "mock_ohlcv+live:sina_us"
    assert any("免费公共报价源 sina_us" in reason for reason in candidates[0].reasons)
    assert candidates[0].ret_20d == pytest.approx(stock_screener._return_at(frame["Close"], 20))


@pytest.mark.unit
def test_screen_stocks_keeps_historical_price_when_live_quote_unavailable(monkeypatch):
    frame = _sample_ohlcv_frame()

    def _raise_quote_error(symbol, trade_date):
        raise RuntimeError("rate limited")

    monkeypatch.setattr(stock_screener, "load_ohlcv", lambda symbol, trade_date: frame)
    monkeypatch.setattr(stock_screener, "fetch_latest_public_quote", _raise_quote_error)

    candidates, warnings = stock_screener.screen_stocks(["AAA"], "2026-06-20", "short")

    assert candidates[0].last_price == pytest.approx(float(frame["Close"].iloc[-1]))
    assert warnings
    assert "最新公共报价不可用" in warnings[0]
    assert "rate limited" in warnings[0]


@pytest.mark.unit
def test_recommendation_pipeline_ranks_candidates_without_modifying_core_graph(monkeypatch, tmp_path):
    candidates = [
        Candidate(
            symbol="AAA",
            sector="semiconductor",
            source="mock",
            last_price=20,
            liquidity_score=75,
            momentum_score=82,
            relative_strength_score=79,
            capital_flow_score=70,
            ret_20d=0.08,
            ret_60d=0.16,
            max_drawdown=-0.06,
            volatility=0.22,
        ),
        Candidate(
            symbol="BBB",
            sector="financials",
            source="mock",
            last_price=30,
            liquidity_score=65,
            momentum_score=50,
            relative_strength_score=48,
            capital_flow_score=55,
            ret_20d=0.01,
            ret_60d=0.03,
            max_drawdown=-0.09,
            volatility=0.18,
        ),
    ]

    monkeypatch.setattr(
        "tradingagents.recommender.recommendation_pipeline.screen_stocks",
        lambda symbols, trade_date, horizon: (candidates, []),
    )

    pipeline = RecommendationPipeline(run_tradingagents=False)
    result = pipeline.recommend(
        market="us",
        universe="AAA,BBB",
        trade_date="2026-06-18",
        horizon="short",
        top_k=1,
        risk_level="balanced",
        candidate_analysis_depth="quick",
        save_dir=tmp_path,
    )

    assert result["recommendations"][0]["symbol"] == "AAA"
    assert result["deep_results"][0]["mode"] == "quick"
    assert "stock_screener" in result["research_plan"]["selected_agents"]
    recommendation = result["recommendations"][0]
    assert recommendation["valid_until"] == "2026-07-02"
    assert recommendation["reference_price"] == 20
    assert recommendation["entry_price_range"] != "-"
    assert recommendation["stop_loss_price"] != "-"
    assert recommendation["committee_consensus"]
    assert recommendation["committee_opinions"]
    assert recommendation["price_basis"]["method"]
    report = render_recommendation_markdown(result)
    assert "大概有效时限" in report
    assert "入场区间" in report
    assert "止损价" in report
    assert "团队价格会议记录" in report
    assert "防过拟合诊断" in report
    assert "Deflated Sharpe代理" in report
    assert "不等同完整 CPCV" in report
    assert "AFML硬闸门" in report


@pytest.mark.unit
def test_strategy_backtester_reports_afml_style_overfit_diagnostics():
    candidates = [
        Candidate(symbol="AAA", ret_20d=0.08, ret_60d=0.15, max_drawdown=-0.05),
        Candidate(symbol="BBB", ret_20d=0.04, ret_60d=0.09, max_drawdown=-0.04),
        Candidate(symbol="CCC", ret_20d=-0.02, ret_60d=0.03, max_drawdown=-0.08),
        Candidate(symbol="DDD", ret_20d=0.03, ret_60d=0.07, max_drawdown=-0.06),
        Candidate(symbol="EEE", ret_20d=0.01, ret_60d=0.02, max_drawdown=-0.03),
    ]

    report = validate_strategy(candidates, "us", "short")

    assert report["sample_size"] == 5
    assert 0 <= report["pbo_proxy"] <= 1
    assert -10 < report["deflated_sharpe_proxy"] < 10
    assert 0 <= report["walk_forward_stability"] <= 1
    assert report["overfitting_risk"] in {"low", "medium", "high"}
    assert report["overfit_penalty"] >= 0
    assert report["effective_trials"] >= report["sample_size"]
    assert "不等同完整 CPCV" in " ".join(report["methodology_notes"])


@pytest.mark.unit
def test_afml_backtest_gate_downgrades_buy_confidence_and_position(monkeypatch, tmp_path):
    candidates = [
        Candidate(
            symbol="AAA",
            sector="semiconductor",
            source="mock",
            last_price=20,
            liquidity_score=90,
            momentum_score=95,
            relative_strength_score=95,
            capital_flow_score=90,
            factor_score=95,
            sector_score=95,
            ret_20d=0.20,
            ret_60d=0.28,
            max_drawdown=-0.03,
            volatility=0.18,
        )
    ]

    monkeypatch.setattr(
        "tradingagents.recommender.recommendation_pipeline.screen_stocks",
        lambda symbols, trade_date, horizon: (candidates, []),
    )
    monkeypatch.setattr(
        "tradingagents.recommender.recommendation_pipeline.validate_strategy",
        lambda *_args, **_kwargs: {
            "strategy_name": "adaptive_factor_screen_v1",
            "status": "ok",
            "valid": True,
            "score": 92.0,
            "pbo_proxy": 0.72,
            "deflated_sharpe_proxy": -0.2,
            "walk_forward_stability": 0.35,
            "sample_quality": "ok",
            "overfitting_risk": "high",
            "methodology_notes": ["mock gate"],
        },
    )

    pipeline = RecommendationPipeline(run_tradingagents=False)
    result = pipeline.recommend(
        market="us",
        universe="AAA",
        trade_date="2026-06-18",
        horizon="short",
        top_k=1,
        risk_level="balanced",
        candidate_analysis_depth="quick",
        save_dir=tmp_path,
    )
    recommendation = result["recommendations"][0]
    gate = recommendation["decision_adjustments"]["backtest_gate"]

    assert gate["force_observe"] is True
    assert recommendation["action"] == "观察"
    assert float(recommendation["position"].rstrip("%")) <= 2.0
    assert recommendation["confidence"] <= 0.55
    assert "AFML硬闸门" in recommendation["no_trade_reason"]
    assert "PBO代理" in gate["summary"]


@pytest.mark.unit
def test_deep_research_uses_a_share_asset_type(monkeypatch, tmp_path):
    captured = []

    class FakeGraph:
        def __init__(self, selected_analysts, config, debug):
            self.selected_analysts = selected_analysts
            self.config = config
            self.debug = debug

        def propagate(self, symbol, trade_date, asset_type="stock"):
            captured.append((symbol, trade_date, asset_type))
            return (
                {
                    "final_trade_decision": "**Rating**: Hold",
                    "trader_investment_plan": "**Action**: Hold",
                },
                "HOLD",
            )

    fake_cli_main = types.ModuleType("cli.main")
    fake_cli_main.save_report_to_disk = lambda final_state, symbol, report_dir: report_dir / "complete_report.md"
    monkeypatch.setitem(sys.modules, "cli.main", fake_cli_main)
    monkeypatch.setattr(
        "tradingagents.recommender.recommendation_pipeline.TradingAgentsGraph",
        FakeGraph,
    )

    pipeline = RecommendationPipeline(run_tradingagents=True)
    results = pipeline._run_deep_research(
        [Candidate(symbol="600519.SS")],
        "2026-06-20",
        "quick",
        1,
        tmp_path,
        market="a_share",
    )

    assert captured == [("600519.SS", "2026-06-20", "a_share")]
    assert results[0].signal == "HOLD"
    assert not results[0].error


@pytest.mark.unit
def test_deep_research_retries_transient_gateway_timeout(monkeypatch, tmp_path):
    captured = []

    class FakeGraph:
        attempts = 0

        def __init__(self, selected_analysts, config, debug):
            self.selected_analysts = selected_analysts
            self.config = config
            self.debug = debug

        def propagate(self, symbol, trade_date, asset_type="stock"):
            FakeGraph.attempts += 1
            captured.append((symbol, trade_date, asset_type))
            if FakeGraph.attempts == 1:
                raise RuntimeError("Error code: 504 - gateway_timeout")
            return (
                {
                    "final_trade_decision": "**Rating**: Hold",
                    "trader_investment_plan": "**Action**: Hold",
                },
                "HOLD",
            )

    fake_cli_main = types.ModuleType("cli.main")
    fake_cli_main.save_report_to_disk = lambda final_state, symbol, report_dir: report_dir / "complete_report.md"
    monkeypatch.setitem(sys.modules, "cli.main", fake_cli_main)
    monkeypatch.setenv("TRADINGAGENTS_DEEP_RESEARCH_TRANSIENT_RETRIES", "1")
    monkeypatch.setenv("TRADINGAGENTS_DEEP_RESEARCH_RETRY_SECONDS", "0")
    monkeypatch.setattr(
        "tradingagents.recommender.recommendation_pipeline.TradingAgentsGraph",
        FakeGraph,
    )

    pipeline = RecommendationPipeline(run_tradingagents=True)
    results = pipeline._run_deep_research(
        [Candidate(symbol="688981.SS")],
        "2026-06-20",
        "quick",
        1,
        tmp_path,
        market="a_share",
    )

    assert captured == [
        ("688981.SS", "2026-06-20", "a_share"),
        ("688981.SS", "2026-06-20", "a_share"),
    ]
    assert results[0].signal == "HOLD"
    assert not results[0].error


@pytest.mark.unit
def test_deep_research_asset_type_inference():
    assert _asset_type_for_deep_research("600519.SS", "a_share") == "a_share"
    assert _asset_type_for_deep_research("000001", "a_share") == "a_share"
    assert _asset_type_for_deep_research("BTC-USD", "crypto") == "crypto"
    assert _asset_type_for_deep_research("AAPL", "us_equity") == "stock"
