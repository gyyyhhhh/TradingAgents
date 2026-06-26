from __future__ import annotations

import datetime as dt
import json
import os
import random
import time
from pathlib import Path
from typing import Any, Callable

from tradingagents.default_config import DEFAULT_CONFIG
from tradingagents.dataflows.interface import route_to_vendor
from tradingagents.dataflows.symbol_utils import is_a_share_symbol, normalize_symbol
from tradingagents.graph.trading_graph import TradingAgentsGraph
from tradingagents.llm_clients.openai_client import is_transient_llm_error

from .agent_registry import AGENT_REGISTRY
from .candidate_ranker import rank_candidates
from .capital_flow_analyzer import analyze_capital_flow
from .factor_researcher import score_factors
from .market_context_router import build_market_context
from .position_sizer import assign_positions
from .portfolio_risk import apply_portfolio_risk_controls
from .research_planner import plan_research
from .schemas import DeepResearchResult
from .sector_analyzer import analyze_sectors
from .stock_screener import screen_stocks
from .strategy_backtester import validate_strategy
from .trade_committee import TradeParameterCommittee
from .universe_builder import build_universe


PROJECT_ROOT = Path(__file__).resolve().parents[2]


def _agent_label(name: str) -> str:
    spec = AGENT_REGISTRY.get(name)
    return spec.label if spec else name


def _mode_label(mode: str | None) -> str:
    return "深入" if mode == "deep" else "快速"


def _safe_symbol_dir(symbol: str) -> str:
    return "".join(ch if ch.isalnum() or ch in "._-" else "_" for ch in symbol)[:40]


def _core_analysts_for_mode(mode: str) -> list[str]:
    if mode == "quick":
        return ["market", "news"]
    return ["market", "social", "news", "fundamentals"]


def _depth_for_mode(mode: str, depth: int) -> int:
    if mode == "quick":
        return 1
    return max(2, min(int(depth or 3), 5))


def _asset_type_for_deep_research(symbol: str, market: str | None = None) -> str:
    """Infer the graph asset type for a candidate before calling the core team."""
    normalized_market = str(market or "").strip().lower()
    if normalized_market in {"crypto", "crypto_asset"}:
        return "crypto"
    if is_a_share_symbol(symbol):
        return "a_share"
    canonical = normalize_symbol(symbol).upper()
    if canonical.endswith("-USD"):
        return "crypto"
    return "stock"


def _deep_research_transient_retries() -> int:
    try:
        return max(0, min(3, int(os.environ.get("TRADINGAGENTS_DEEP_RESEARCH_TRANSIENT_RETRIES", "1"))))
    except ValueError:
        return 1


def _deep_research_retry_delay(attempt: int) -> float:
    try:
        base = max(0.0, min(30.0, float(os.environ.get("TRADINGAGENTS_DEEP_RESEARCH_RETRY_SECONDS", "8"))))
    except ValueError:
        base = 8.0
    return min(60.0, base * (2 ** attempt)) + random.uniform(0.0, min(1.0, base))


class RecommendationPipeline:
    """Outer stock-picking pipeline that dynamically routes specialist roles.

    The core TradingAgents graph stays unchanged and is reused only after
    screening produces a small candidate set.
    """

    def __init__(
        self,
        config: dict[str, Any] | None = None,
        *,
        progress: Callable[[str, str, int], None] | None = None,
        run_tradingagents: bool = True,
        llm_callbacks: list[Any] | None = None,
    ):
        self.config = (config or DEFAULT_CONFIG).copy()
        self.progress = progress
        self.run_tradingagents = run_tradingagents
        self.llm_callbacks = llm_callbacks or []

    def _emit(self, stage: str, message: str, percent: int) -> None:
        if self.progress:
            self.progress(stage, message, percent)

    def recommend(
        self,
        *,
        market: str,
        universe: str,
        trade_date: str,
        horizon: str = "swing",
        top_k: int = 5,
        risk_level: str = "balanced",
        candidate_analysis_depth: str = "quick",
        research_depth: int = 3,
        data_available: dict[str, bool] | None = None,
        save_dir: Path | None = None,
    ) -> dict[str, Any]:
        started_at = dt.datetime.now()
        top_k = max(1, min(int(top_k or 5), 10))
        mode = "deep" if str(candidate_analysis_depth).lower() == "deep" else "quick"
        save_dir = save_dir or PROJECT_ROOT / "reports" / f"recommendation_{market}_{dt.datetime.now().strftime('%Y%m%d_%H%M%S')}"
        save_dir.mkdir(parents=True, exist_ok=True)

        self._emit("路由", "市场环境路由器正在判断市场和数据可用性", 6)
        context = build_market_context(
            market=market,
            research_mode="stock_pick",
            horizon=horizon,
            universe=universe,
            data_available=data_available,
        )
        plan = plan_research(context)

        self._emit("股票池", "构建股票池并读取行情数据", 14)
        symbols = build_universe(context.market, universe, limit=60)
        candidates, warnings = screen_stocks(symbols, trade_date, context.horizon)
        if not candidates:
            raise RuntimeError("股票筛选器没有得到可用候选，请扩大股票池或检查数据源")

        self._emit("行业", "行业/景气度与资金流分析", 28)
        sector_report = analyze_sectors(candidates, context.market, context.horizon)
        capital_flow_report = analyze_capital_flow(candidates, context.market)
        macro_report = ""
        if plan.agent_weights.get("macro_analyst") or plan.agent_weights.get("economic_cycle_analyst"):
            try:
                macro_report = route_to_vendor("get_macro_data", trade_date, 730, None)
            except Exception as exc:
                warnings.append(f"FRED 宏观数据暂不可用：{exc}")

        self._emit("因子", "因子研究员正在做多因子排序", 40)
        scored = score_factors(candidates, context.market, sector_report)

        self._emit("回测", "策略回测员正在做轻量历史有效性校验", 50)
        backtest_report = validate_strategy(scored[: max(top_k * 2, top_k)], context.market, context.horizon)
        shortlist = scored[:top_k]

        self._emit("逐票", f"对前 {len(shortlist)} 个候选逐票调用原交易团队（{mode}）", 58)
        deep_results = self._run_deep_research(
            shortlist,
            trade_date,
            mode,
            research_depth,
            save_dir / "candidates",
            market=context.market,
        )

        self._emit("排序", "综合板块、因子、回测、原交易团队结论与风险分重新排名", 84)
        ranked = rank_candidates(shortlist, deep_results, backtest_report)
        recommendations = assign_positions(
            ranked,
            market_regime=sector_report.get("market_regime", "neutral"),
            risk_level=risk_level,
            horizon=context.horizon,
            top_k=top_k,
            trade_date=trade_date,
        )
        self._emit("交易参数会议", "团队成员共同讨论入场、止损、止盈和有效期", 86)
        committee = TradeParameterCommittee.from_config(
            self.config,
            enable_llm=self.run_tradingagents and bool(self.config.get("trade_committee_enabled", True)),
        )
        warnings.extend(
            committee.refine_recommendations(
                recommendations,
                ranked,
                context=context,
                plan=plan,
                sector_report=sector_report,
                capital_flow_report=capital_flow_report,
                backtest_report=backtest_report,
                trade_date=trade_date,
                risk_level=risk_level,
                analysis_mode=mode,
                progress=self._emit,
            )
        )
        self._emit("组合风控", "风险主管/组合经理正在校验总仓位、现金比例和AFML硬闸门", 94)
        portfolio_risk = apply_portfolio_risk_controls(
            recommendations,
            risk_level=risk_level,
            market_regime=sector_report.get("market_regime", "neutral"),
            backtest_report=backtest_report,
        )
        warnings.extend(portfolio_risk.get("notes") or [])

        result = {
            "market": context.market,
            "asset_class": context.asset_class,
            "trade_date": trade_date,
            "horizon": context.horizon,
            "risk_level": risk_level,
            "candidate_analysis_depth": mode,
            "context": context.to_dict(),
            "research_plan": plan.to_dict(),
            "agent_registry": {
                key: {
                    "label": spec.label,
                    "layer": spec.layer,
                    "source": spec.source,
                }
                for key, spec in AGENT_REGISTRY.items()
            },
            "symbols": symbols,
            "sector_report": sector_report,
            "capital_flow_report": capital_flow_report,
            "macro_report": macro_report,
            "backtest_report": backtest_report,
            "screened_candidates": [item.to_dict() for item in scored],
            "deep_results": [item.to_dict() for item in deep_results],
            "recommendations": [item.to_dict() for item in recommendations],
            "portfolio_risk": portfolio_risk,
            "warnings": warnings,
            "started_at": started_at.isoformat(timespec="seconds"),
            "finished_at": dt.datetime.now().isoformat(timespec="seconds"),
        }
        return result

    def _run_deep_research(
        self,
        candidates,
        trade_date: str,
        mode: str,
        research_depth: int,
        candidates_dir: Path,
        market: str | None = None,
    ) -> list[DeepResearchResult]:
        candidates_dir.mkdir(parents=True, exist_ok=True)
        if not self.run_tradingagents:
            return [
                DeepResearchResult(symbol=item.symbol, mode=mode, signal="观察", final_decision="测试模式未调用原交易团队")
                for item in candidates
            ]

        config = self.config.copy()
        depth = _depth_for_mode(mode, research_depth)
        config["max_debate_rounds"] = depth
        config["max_risk_discuss_rounds"] = depth
        config["checkpoint_enabled"] = False
        selected = _core_analysts_for_mode(mode)
        max_transient_retries = _deep_research_transient_retries()

        results: list[DeepResearchResult] = []
        for index, candidate in enumerate(candidates, start=1):
            symbol = candidate.symbol
            asset_type = _asset_type_for_deep_research(symbol, market)
            try:
                self._emit(
                    "逐票",
                    f"{symbol} 原交易团队开始分析 ({index}/{len(candidates)})，模型和数据源调用可能需要几分钟",
                    58 + int(8 * (index - 1) / max(len(candidates), 1)),
                )
                final_state = None
                signal = None
                for attempt in range(max_transient_retries + 1):
                    graph_kwargs: dict[str, Any] = {
                        "selected_analysts": selected,
                        "config": config,
                        "debug": False,
                    }
                    if self.llm_callbacks:
                        graph_kwargs["callbacks"] = self.llm_callbacks
                    graph = TradingAgentsGraph(**graph_kwargs)
                    try:
                        final_state, signal = graph.propagate(symbol, trade_date, asset_type=asset_type)
                        break
                    except Exception as retry_exc:
                        if attempt >= max_transient_retries or not is_transient_llm_error(retry_exc):
                            raise
                        delay = _deep_research_retry_delay(attempt)
                        self._emit(
                            "逐票",
                            f"{symbol} 模型接口 504/连接超时，{delay:.0f}s 后重试 ({attempt + 1}/{max_transient_retries})",
                            58 + int(8 * (index - 1) / max(len(candidates), 1)),
                        )
                        if delay > 0:
                            time.sleep(delay)
                if final_state is None:
                    raise RuntimeError("deep research did not return a final state")
                report_dir = candidates_dir / _safe_symbol_dir(symbol)
                from cli.main import save_report_to_disk

                markdown = save_report_to_disk(final_state, symbol, report_dir)
                result = DeepResearchResult(
                    symbol=symbol,
                    mode=mode,
                    signal=str(signal or ""),
                    final_decision=str(final_state.get("final_trade_decision") or ""),
                    trader_plan=str(final_state.get("trader_investment_plan") or ""),
                    report_dir=str(report_dir),
                    markdown=str(markdown),
                    docx=str(report_dir / "complete_report.docx"),
                )
            except Exception as exc:
                detail = str(exc)
                if is_transient_llm_error(detail):
                    detail = (
                        "模型接口连续 504/连接超时，原交易团队逐票分析未完成；"
                        "这属于上游中转站临时不可用，不是 A 股数据源缺失。"
                        f" 原始错误：{detail}"
                    )
                result = DeepResearchResult(symbol=symbol, mode=mode, error=detail)
            results.append(result)
            self._emit("逐票", f"{symbol} 原交易团队分析完成 ({index}/{len(candidates)})", 58 + int(24 * index / max(len(candidates), 1)))
        return results


def render_recommendation_markdown(result: dict[str, Any]) -> str:
    plan = result.get("research_plan") or {}
    sector = result.get("sector_report") or {}
    flow = result.get("capital_flow_report") or {}
    backtest = result.get("backtest_report") or {}
    lines = [
        "# 智能荐股报告",
        "",
        "仅供研究参考，不构成投资建议。该模块先做动态路由和分层筛选，再把候选股交给原交易团队逐票分析。",
        "",
        f"- 市场：{result.get('market')}",
        f"- 周期：{result.get('horizon')}",
        f"- 风险偏好：{result.get('risk_level')}",
        f"- 逐票分析深度：{_mode_label(result.get('candidate_analysis_depth'))}",
        f"- 市场状态：{sector.get('market_regime', '-')}",
        "",
        "## 动态路由结果",
        "",
        f"- 已调用成员：{', '.join(_agent_label(name) for name in (plan.get('selected_agents') or []))}",
        "",
        "### 跳过成员",
        "",
    ]
    skipped = plan.get("skipped_agents") or {}
    if skipped:
        lines.extend(f"- {_agent_label(name)}: {reason}" for name, reason in skipped.items())
    else:
        lines.append("- 无")
    lines.extend(["", "## 板块与资金", ""])
    for row in sector.get("leading_sectors") or []:
        lines.append(f"- {row.get('sector')}: {row.get('score')}，{row.get('reason')}")
    lines.append(f"- 资金状态：{flow.get('flow_state')}，平均资金分：{flow.get('average_flow_score')}")
    macro_report = str(result.get("macro_report") or "").strip()
    if macro_report:
        lines.extend(["", "## FRED 宏观指标快照", "", macro_report])
    lines.extend(["", "## 回测/验证摘要", ""])
    lines.append(
        f"- 策略：{backtest.get('strategy_name')}，状态：{backtest.get('status')}，有效：{backtest.get('valid')}，分数：{backtest.get('score')}"
    )
    if "pbo_proxy" in backtest or "deflated_sharpe_proxy" in backtest:
        lines.append(
            f"- 防过拟合诊断：PBO代理 {backtest.get('pbo_proxy', '-')}（{backtest.get('overfitting_risk', '-')}），"
            f"Deflated Sharpe代理 {backtest.get('deflated_sharpe_proxy', '-')}，"
            f"Walk-forward稳定性 {backtest.get('walk_forward_stability', '-')}，"
            f"样本质量 {backtest.get('sample_quality', '-')}"
        )
        lines.append(
            f"- 原始分 {backtest.get('raw_score', '-')}，防过拟合折扣 {backtest.get('overfit_penalty', '-')}，"
            f"有效试验数估计 {backtest.get('effective_trials', '-')}"
        )
    for note in backtest.get("methodology_notes") or []:
        lines.append(f"- 方法说明：{note}")
    if backtest.get("warning"):
        lines.append(f"- 警告：{backtest.get('warning')}")
    portfolio = result.get("portfolio_risk") or {}
    if portfolio:
        lines.extend(["", "## 组合风控", ""])
        lines.append(f"- 风险偏好：{portfolio.get('risk_level')}，市场状态：{portfolio.get('market_regime')}")
        lines.append(
            f"- 风险预算：{float(portfolio.get('risk_budget') or 0):.1%}，"
            f"行业预算：{float(portfolio.get('sector_cap') or 0):.1%}，"
            f"调整前总仓位：{float(portfolio.get('total_position_before') or 0):.1%}，"
            f"调整后总仓位：{float(portfolio.get('total_position_after') or 0):.1%}，"
            f"现金比例：{float(portfolio.get('cash_position') or 0):.1%}"
        )
        methodology = portfolio.get("methodology") or []
        if methodology:
            lines.append("- 方法栈：" + "；".join(str(item) for item in methodology))
        apm = portfolio.get("apm") or {}
        if apm:
            lines.append(
                f"- APM主动管理：IC代理 {float(apm.get('ic_proxy') or 0):.3f}，"
                f"广度 {float(apm.get('breadth_proxy') or 0):.2f}，"
                f"传导系数 {float(apm.get('transfer_coefficient') or 0):.2f}，"
                f"预期信息比率 {float(apm.get('expected_information_ratio') or 0):.3f}，"
                f"主动风险预算 {float(apm.get('active_risk_budget') or 0):.1%}"
            )
        systematic = portfolio.get("systematic_trading") or {}
        if systematic:
            lines.append(
                f"- 系统交易风控：波动目标 {float(systematic.get('volatility_target') or 0):.1%}，"
                f"估计组合波动 {float(systematic.get('estimated_portfolio_volatility_after_targeting') or 0):.1%}，"
                f"单票上限 {float(systematic.get('max_single_position') or 0):.1%}"
            )
        sector_after = portfolio.get("sector_exposure_after_caps") or {}
        if sector_after:
            exposure_text = "，".join(f"{sector}: {float(value or 0):.1%}" for sector, value in sector_after.items())
            lines.append(f"- 行业暴露：{exposure_text}")
        risk_contrib = portfolio.get("risk_contributions") or {}
        if risk_contrib:
            contribution_text = "，".join(f"{symbol}: {float(value or 0):.1%}" for symbol, value in risk_contrib.items())
            lines.append(f"- 风险贡献：{contribution_text}")
        hrp = portfolio.get("hrp") or {}
        if hrp.get("target_weights"):
            target_text = "，".join(
                f"{symbol}: {float(value or 0):.1%}" for symbol, value in (hrp.get("target_weights") or {}).items()
            )
            lines.append(f"- HRP目标权重：{target_text}")
        bl = portfolio.get("black_litterman") or {}
        if bl.get("target_weights"):
            target_text = "，".join(
                f"{symbol}: {float(value or 0):.1%}" for symbol, value in (bl.get("target_weights") or {}).items()
            )
            lines.append(f"- Black-Litterman融合权重：{target_text}")
        afml_gate = portfolio.get("afml_gate") or {}
        if afml_gate.get("active"):
            lines.append(f"- AFML组合硬闸门：{afml_gate.get('summary')}")
        for note in portfolio.get("notes") or []:
            lines.append(f"- 组合经理说明：{note}")
    lines.extend(["", "## 最终推荐", ""])
    lines.append("| 排名 | 代码 | 动作 | 仓位 | 置信度 | 综合分 | 大概有效时限 | 参考价 | 入场区间 | 止损价 |")
    lines.append("|---:|---|---|---:|---:|---:|---|---:|---|---:|")
    for row in result.get("recommendations") or []:
        reference_price = row.get("reference_price")
        reference_text = "-" if reference_price is None else str(reference_price)
        lines.append(
            f"| {row.get('rank')} | {row.get('symbol')} | {row.get('action')} | {row.get('position')} | "
            f"{float(row.get('confidence') or 0):.2f} | {float(row.get('final_score') or 0):.1f} | "
            f"{row.get('valid_until') or row.get('validity_window')} | {reference_text} | "
            f"{row.get('entry_price_range') or row.get('entry_plan')} | {row.get('stop_loss_price') or row.get('stop_loss')} |"
        )
    lines.extend(["", "### 交易参数说明", ""])
    for row in result.get("recommendations") or []:
        lines.extend(
            [
                f"#### {row.get('rank')}. {row.get('symbol')}",
                "",
                f"- 团队共识：{row.get('committee_consensus') or '-'}",
                f"- 大概有效时限：{row.get('validity_window')}",
                f"- 入场计划：{row.get('entry_plan')}",
                f"- 止损规则：{row.get('stop_loss')}",
                f"- 止盈/跟踪：{row.get('take_profit')}",
                f"- 暂不交易原因：{row.get('no_trade_reason') or '-'}",
                f"- AFML硬闸门：{((row.get('decision_adjustments') or {}).get('backtest_gate') or {}).get('summary') or '未触发'}",
                f"- 评分构成：{json.dumps(((row.get('decision_adjustments') or {}).get('score_components') or {}), ensure_ascii=False)}",
                f"- 扣分项：{json.dumps(((row.get('decision_adjustments') or {}).get('score_penalties') or {}), ensure_ascii=False)}",
                f"- 组合风控调整：{json.dumps(((row.get('decision_adjustments') or {}).get('portfolio_risk_control') or {}), ensure_ascii=False)}",
                "",
            ]
        )
        opinions = row.get("committee_opinions") or []
        if opinions:
            lines.extend(["团队价格会议记录：", ""])
            for opinion in opinions:
                lines.append(
                    f"- {opinion.get('analyst')}: {opinion.get('stance')}，"
                    f"入场 {opinion.get('preferred_entry_low')}-{opinion.get('preferred_entry_high')}，"
                    f"止损 {opinion.get('stop_loss')}，理由：{opinion.get('reasoning')}"
                )
            dissenting = row.get("dissenting_views") or []
            if dissenting:
                lines.extend(["", "主要分歧意见："])
                lines.extend(f"- {item}" for item in dissenting)
            lines.append("")
    lines.extend(["", "## 候选评分明细", ""])
    lines.append("| 代码 | 板块 | 预评分 | 因子分 | 板块分 | 资金分 | 20日 | 60日 | 来源 |")
    lines.append("|---|---|---:|---:|---:|---:|---:|---:|---|")
    for row in result.get("screened_candidates") or []:
        lines.append(
            f"| {row.get('symbol')} | {row.get('sector')} | {float(row.get('pre_score') or 0):.1f} | "
            f"{float(row.get('factor_score') or 0):.1f} | {float(row.get('sector_score') or 0):.1f} | "
            f"{float(row.get('capital_flow_score') or 0):.1f} | {float(row.get('ret_20d') or 0):.1%} | "
            f"{float(row.get('ret_60d') or 0):.1%} | {row.get('source')} |"
        )
    warnings = result.get("warnings") or []
    if warnings:
        lines.extend(["", "## 数据警告", ""])
        lines.extend(f"- {warning}" for warning in warnings[:40])
    lines.extend(["", "## 逐票原交易团队报告", ""])
    for row in result.get("deep_results") or []:
        if row.get("error"):
            lines.append(f"- {row.get('symbol')}: 分析失败，{row.get('error')}")
        else:
            lines.append(f"- {row.get('symbol')}: {row.get('signal')}，报告目录：{row.get('report_dir')}")
    return "\n".join(lines) + "\n"


def save_recommendation_artifacts(result: dict[str, Any], save_dir: Path) -> tuple[Path, Path, Path]:
    save_dir.mkdir(parents=True, exist_ok=True)
    markdown = render_recommendation_markdown(result)
    markdown_path = save_dir / "complete_report.md"
    docx_path = save_dir / "complete_report.docx"
    json_path = save_dir / "recommendation.json"
    portfolio_risk_path = save_dir / "portfolio_risk.json"
    markdown_path.write_text(markdown, encoding="utf-8")
    json_path.write_text(json.dumps(result, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    portfolio_risk_path.write_text(
        json.dumps(result.get("portfolio_risk") or {}, ensure_ascii=False, indent=2, default=str),
        encoding="utf-8",
    )
    from cli.main import save_markdown_report_as_docx

    save_markdown_report_as_docx(markdown, docx_path)
    return markdown_path, docx_path, json_path
