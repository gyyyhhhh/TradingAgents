from __future__ import annotations

import json
import math
import re
from typing import Any, Literal

from pydantic import BaseModel, Field, ValidationError

from tradingagents.agents.utils.structured import bind_structured, record_structured_metric
from tradingagents.llm_clients import create_llm_client

from .agent_registry import AGENT_REGISTRY
from .schemas import AgentPlan, Candidate, DeepResearchResult, MarketContext, Recommendation


VIRTUAL_MEMBERS = {
    "trader": "交易员",
    "risk_manager": "风险主管/组合经理",
}


class CommitteeOpinion(BaseModel):
    analyst: str = Field(description="成员名称，例如 市场技术分析师。")
    stance: Literal["支持买入", "谨慎等待", "反对交易"] = Field(description="该成员对本次交易的态度。")
    support_level: float | None = Field(default=None, description="关键支撑价；没有可靠依据则为 null。")
    resistance_level: float | None = Field(default=None, description="关键压力价；没有可靠依据则为 null。")
    preferred_entry_low: float | None = Field(default=None, description="建议入场区间下沿。")
    preferred_entry_high: float | None = Field(default=None, description="建议入场区间上沿。")
    stop_loss: float | None = Field(default=None, description="建议止损价。")
    take_profit: float | None = Field(default=None, description="建议第一止盈或减仓价。")
    can_chase: bool = Field(description="是否允许突破后追高小仓确认。")
    must_wait_pullback: bool = Field(description="是否必须等待回踩确认。")
    confidence: Literal["low", "medium", "high"] = Field(description="该成员对价格建议的信心。")
    reasoning: str = Field(description="一句到三句话说明依据，只能基于已给数据。")
    invalid_conditions: list[str] = Field(default_factory=list, description="交易失效条件。")


class CommitteeDecision(BaseModel):
    action: Literal["买入", "观察", "回避"] = Field(description="最终交易动作。")
    consensus: Literal["强", "中", "弱"] = Field(description="团队共识强度。")
    entry_low: float | None = Field(default=None, description="最终入场区间下沿。")
    entry_high: float | None = Field(default=None, description="最终入场区间上沿。")
    stop_loss: float | None = Field(default=None, description="最终止损价。")
    take_profit: float | None = Field(default=None, description="最终止盈或减仓参考价。")
    valid_until: str | None = Field(default=None, description="信号大概有效到期日，YYYY-MM-DD。")
    validity_window: str = Field(description="有效时限中文说明。")
    position_adjustment: str = Field(description="仓位调整建议。")
    no_trade_reason: str = Field(default="", description="若不建议交易，写明原因。")
    dissenting_views: list[str] = Field(default_factory=list, description="主要分歧意见。")
    reasoning: str = Field(description="主理人最终整合理由。")


def _member_label(name: str) -> str:
    if name in VIRTUAL_MEMBERS:
        return VIRTUAL_MEMBERS[name]
    spec = AGENT_REGISTRY.get(name)
    return spec.label if spec else name


def select_committee_members(context: MarketContext, plan: AgentPlan) -> list[str]:
    selected = set(plan.selected_agents or [])
    members: list[str] = []

    def add(name: str) -> None:
        if name in members:
            return
        if name in VIRTUAL_MEMBERS or name in selected:
            members.append(name)

    for name in (
        "market_analyst",
        "stock_screener",
        "capital_flow_analyst",
        "factor_researcher",
        "strategy_backtester",
        "trader",
        "risk_manager",
    ):
        add(name)

    for name in ("sector_analyst", "sector_rotation_strategist"):
        add(name)

    if context.horizon in {"medium_term", "long_term"}:
        for name in (
            "macro_analyst",
            "economic_cycle_analyst",
            "fundamentals_analyst",
            "sector_prosperity_analyst",
        ):
            add(name)

    if context.horizon in {"intraday", "swing"}:
        for name in ("smc_orderflow_analyst", "harmonic_pattern_analyst", "elliott_wave_analyst"):
            add(name)

    if context.market == "crypto":
        for name in ("onchain_stablecoin_flow_analyst", "liquidation_microstructure_analyst"):
            add(name)

    return members


def _model_dict(value: Any) -> dict[str, Any]:
    if isinstance(value, BaseModel):
        if hasattr(value, "model_dump"):
            return value.model_dump()
        return value.dict()
    if hasattr(value, "dict"):
        return value.dict()
    if isinstance(value, dict):
        return value
    return {}


def _provider_kwargs(config: dict[str, Any]) -> dict[str, Any]:
    kwargs: dict[str, Any] = {}
    temperature = config.get("temperature")
    if temperature not in (None, ""):
        kwargs["temperature"] = float(temperature)
    provider = str(config.get("llm_provider", "")).lower()
    if provider == "google" and config.get("google_thinking_level"):
        kwargs["thinking_level"] = config.get("google_thinking_level")
    elif provider == "openai" and config.get("openai_reasoning_effort"):
        kwargs["reasoning_effort"] = config.get("openai_reasoning_effort")
    elif provider == "anthropic" and config.get("anthropic_effort"):
        kwargs["effort"] = config.get("anthropic_effort")
    return kwargs


def _record_committee_structured_failure(exc: Exception, agent_name: str) -> None:
    record_structured_metric("structured_failures", agent_name)
    text = str(exc).lower()
    if any(marker in text for marker in ("504", "gateway timeout", "gateway_timeout", "timeout", "timed out")):
        record_structured_metric("structured_timeout_failures", agent_name)
    if isinstance(exc, ValidationError):
        record_structured_metric("structured_pydantic_failures", agent_name)
        missing = sum(1 for item in exc.errors() if item.get("type") == "missing")
        for _ in range(missing):
            record_structured_metric("structured_missing_field_failures", agent_name)
    elif "validation" in text or "pydantic" in text:
        record_structured_metric("structured_pydantic_failures", agent_name)
    if "missing" in text or "field required" in text:
        record_structured_metric("structured_missing_field_failures", agent_name)


def _coerce_structured_result(value: Any, schema: type[BaseModel], agent_name: str) -> BaseModel:
    if isinstance(value, schema):
        return value
    data = _model_dict(value)
    if not data:
        raise ValueError(f"{agent_name}: structured output could not be converted to {schema.__name__}")
    return schema(**data)


def _invoke_structured_runnable(
    structured: Any,
    prompt: Any,
    agent_name: str,
    schema: type[BaseModel] | None = None,
) -> Any:
    record_structured_metric("structured_attempts", agent_name)
    try:
        raw_result = structured.invoke(prompt)
        result = _coerce_structured_result(raw_result, schema, agent_name) if schema is not None else raw_result
        record_structured_metric("structured_successes", agent_name)
        return result
    except Exception as exc:
        _record_committee_structured_failure(exc, agent_name)
        raise


def _float_or_none(value: Any) -> float | None:
    try:
        if value is None or value == "":
            return None
        result = float(value)
        return result if math.isfinite(result) else None
    except (TypeError, ValueError):
        return None


def _range_from_text(value: str) -> tuple[float | None, float | None]:
    numbers = [float(item) for item in re.findall(r"\d+(?:\.\d+)?", str(value or ""))]
    if len(numbers) >= 2:
        return min(numbers[0], numbers[1]), max(numbers[0], numbers[1])
    if len(numbers) == 1:
        return numbers[0], numbers[0]
    return None, None


def _price_decimals(price: float | None) -> int:
    if price is None:
        return 2
    if price >= 1000:
        return 1
    if price >= 1:
        return 2
    return 4


def _fmt_price(price: float | None, reference: float | None) -> str:
    if price is None or not math.isfinite(price):
        return "-"
    return f"{price:.{_price_decimals(reference)}f}"


def _position_value(position: str) -> float:
    match = re.search(r"-?\d+(?:\.\d+)?", str(position or ""))
    if not match:
        return 0.0
    value = float(match.group(0))
    return value / 100.0 if value > 1 else value


def _format_position(value: float) -> str:
    return f"{max(0.0, min(0.10, value)):.1%}"


def _max_entry_deviation(horizon: str) -> float:
    return {
        "intraday": 0.05,
        "swing": 0.15,
        "medium_term": 0.25,
        "long_term": 0.35,
    }.get(horizon, 0.15)


class TradeParameterCommittee:
    def __init__(
        self,
        *,
        quick_llm: Any | None = None,
        deep_llm: Any | None = None,
        enable_llm: bool = True,
    ):
        self.quick_llm = quick_llm
        self.deep_llm = deep_llm or quick_llm
        self.enable_llm = enable_llm and (self.quick_llm is not None or self.deep_llm is not None)

    @classmethod
    def from_config(cls, config: dict[str, Any], *, enable_llm: bool = True) -> "TradeParameterCommittee":
        if not enable_llm:
            return cls(enable_llm=False)
        kwargs = _provider_kwargs(config)
        provider = str(config.get("llm_provider", "openai")).lower()
        base_url = config.get("backend_url")
        try:
            quick_client = create_llm_client(
                provider=provider,
                model=config.get("quick_think_llm"),
                base_url=base_url,
                **kwargs,
            )
            deep_client = create_llm_client(
                provider=provider,
                model=config.get("deep_think_llm"),
                base_url=base_url,
                **kwargs,
            )
            return cls(quick_llm=quick_client.get_llm(), deep_llm=deep_client.get_llm(), enable_llm=True)
        except Exception:
            return cls(enable_llm=False)

    def refine_recommendations(
        self,
        recommendations: list[Recommendation],
        ranked: list[dict[str, Any]],
        *,
        context: MarketContext,
        plan: AgentPlan,
        sector_report: dict[str, Any],
        capital_flow_report: dict[str, Any],
        backtest_report: dict[str, Any],
        trade_date: str,
        risk_level: str,
        analysis_mode: str = "deep",
        progress: Any | None = None,
    ) -> list[str]:
        warnings: list[str] = []
        ranked_by_symbol = {row["candidate"].symbol: row for row in ranked if row.get("candidate")}
        members = select_committee_members(context, plan)
        for index, recommendation in enumerate(recommendations, start=1):
            row = ranked_by_symbol.get(recommendation.symbol)
            if not row:
                continue
            if progress:
                progress(
                    "交易参数会议",
                    f"{recommendation.symbol} 团队成员讨论入场、止损和有效期 ({index}/{len(recommendations)})",
                    84 + int(8 * index / max(len(recommendations), 1)),
                )
            warning = self._review_one(
                recommendation,
                row,
                members=members,
                context=context,
                sector_report=sector_report,
                capital_flow_report=capital_flow_report,
                backtest_report=backtest_report,
                trade_date=trade_date,
                risk_level=risk_level,
                analysis_mode=analysis_mode,
            )
            if warning:
                warnings.append(warning)
        return warnings

    def _review_one(
        self,
        recommendation: Recommendation,
        row: dict[str, Any],
        *,
        members: list[str],
        context: MarketContext,
        sector_report: dict[str, Any],
        capital_flow_report: dict[str, Any],
        backtest_report: dict[str, Any],
        trade_date: str,
        risk_level: str,
        analysis_mode: str,
    ) -> str:
        candidate: Candidate = row["candidate"]
        deep: DeepResearchResult | None = row.get("deep_result")
        baseline = self._baseline(recommendation)
        shared_context = self._shared_context(
            recommendation,
            row,
            context=context,
            sector_report=sector_report,
            capital_flow_report=capital_flow_report,
            backtest_report=backtest_report,
            trade_date=trade_date,
            risk_level=risk_level,
        )

        use_llm_committee = str(analysis_mode).lower() != "quick"
        opinions = [
            self._member_opinion(
                member,
                candidate,
                recommendation,
                baseline,
                shared_context,
                use_llm=use_llm_committee,
            )
            for member in members
        ]
        decision = self._chair_decision(
            recommendation,
            baseline,
            opinions,
            shared_context,
            use_llm=use_llm_committee,
        )
        warning = self._apply_decision(recommendation, decision, opinions, baseline, context.horizon)
        recommendation.committee_opinions = [_model_dict(item) for item in opinions]
        recommendation.price_basis = {
            "method": "全模型团队讨论 + 量化底线校验" if self.enable_llm else "测试/兜底模式：量化底线 + 规则化成员意见",
            "analysis_mode": str(analysis_mode).lower(),
            "quant_baseline": baseline,
            "members": [_member_label(member) for member in members],
            "source": {
                "candidate": candidate.to_dict(),
                "deep_research": deep.to_dict() if deep else {},
            },
        }
        return warning

    def _baseline(self, recommendation: Recommendation) -> dict[str, Any]:
        entry_low, entry_high = _range_from_text(recommendation.entry_price_range)
        return {
            "validity_window": recommendation.validity_window,
            "valid_until": recommendation.valid_until,
            "reference_price": recommendation.reference_price,
            "entry_low": entry_low,
            "entry_high": entry_high,
            "entry_price_range": recommendation.entry_price_range,
            "stop_loss": _float_or_none(recommendation.stop_loss_price),
            "stop_loss_price": recommendation.stop_loss_price,
            "take_profit": recommendation.take_profit,
            "entry_plan": recommendation.entry_plan,
            "stop_rule": recommendation.stop_loss,
        }

    def _shared_context(
        self,
        recommendation: Recommendation,
        row: dict[str, Any],
        *,
        context: MarketContext,
        sector_report: dict[str, Any],
        capital_flow_report: dict[str, Any],
        backtest_report: dict[str, Any],
        trade_date: str,
        risk_level: str,
    ) -> str:
        candidate: Candidate = row["candidate"]
        deep: DeepResearchResult | None = row.get("deep_result")
        payload = {
            "symbol": recommendation.symbol,
            "market": context.market,
            "asset_class": context.asset_class,
            "horizon": context.horizon,
            "trade_date": trade_date,
            "risk_level": risk_level,
            "final_score": recommendation.final_score,
            "current_action": recommendation.action,
            "current_position": recommendation.position,
            "candidate_metrics": candidate.to_dict(),
            "sector_report": sector_report,
            "capital_flow_report": capital_flow_report,
            "backtest_report": backtest_report,
            "deep_research": deep.to_dict() if deep else {},
        }
        return json.dumps(payload, ensure_ascii=False, default=str)

    def _member_opinion(
        self,
        member: str,
        candidate: Candidate,
        recommendation: Recommendation,
        baseline: dict[str, Any],
        shared_context: str,
        *,
        use_llm: bool = True,
    ) -> CommitteeOpinion:
        label = _member_label(member)
        if not use_llm or not self.enable_llm or self.quick_llm is None:
            return self._fallback_opinion(label, candidate, recommendation, baseline)

        prompt = [
            {
                "role": "system",
                "content": (
                    f"你是{label}。你正在参加荐股交易参数会议，只能根据给定数据发表观点。"
                    "如果数据不足，必须明确说等待确认，不允许编造价格。输出中文。"
                ),
            },
            {
                "role": "user",
                "content": (
                    "请给出你的结构化意见：支撑位、压力位、是否可追高、是否必须等回踩、"
                    "入场区间、止损线、止盈/减仓位、失效条件和理由。\n\n"
                    f"量化基准：{json.dumps(baseline, ensure_ascii=False)}\n\n"
                    f"已知上下文：{shared_context}"
                ),
            },
        ]
        structured = bind_structured(self.quick_llm, CommitteeOpinion, label)
        try:
            if structured is not None:
                return _invoke_structured_runnable(structured, prompt, label, CommitteeOpinion)
            response = self.quick_llm.invoke(prompt)
            fallback = self._fallback_opinion(label, candidate, recommendation, baseline)
            fallback.reasoning = str(getattr(response, "content", response))[:800]
            return fallback
        except Exception as exc:
            fallback = self._fallback_opinion(label, candidate, recommendation, baseline)
            fallback.reasoning = f"模型发言失败，使用量化基准兜底：{exc}"
            return fallback

    def _fallback_opinion(
        self,
        label: str,
        candidate: Candidate,
        recommendation: Recommendation,
        baseline: dict[str, Any],
    ) -> CommitteeOpinion:
        action = "支持买入" if recommendation.action == "买入" else "谨慎等待" if recommendation.action == "观察" else "反对交易"
        confidence = "high" if recommendation.confidence >= 0.75 else "medium" if recommendation.confidence >= 0.55 else "low"
        return CommitteeOpinion(
            analyst=label,
            stance=action,
            support_level=baseline.get("entry_low"),
            resistance_level=baseline.get("entry_high"),
            preferred_entry_low=baseline.get("entry_low"),
            preferred_entry_high=baseline.get("entry_high"),
            stop_loss=baseline.get("stop_loss"),
            take_profit=None,
            can_chase=candidate.momentum_score >= 70 and candidate.capital_flow_score >= 60,
            must_wait_pullback=candidate.capital_flow_score < 60 or candidate.volatility is not None and candidate.volatility > 0.45,
            confidence=confidence,
            reasoning=f"{label}基于候选分、动量、资金流和量化基准给出兜底意见。",
            invalid_conditions=list(recommendation.invalid_conditions[:3]),
        )

    def _chair_decision(
        self,
        recommendation: Recommendation,
        baseline: dict[str, Any],
        opinions: list[CommitteeOpinion],
        shared_context: str,
        *,
        use_llm: bool = True,
    ) -> CommitteeDecision:
        if not use_llm or not self.enable_llm or self.deep_llm is None:
            return self._fallback_decision(recommendation, baseline, opinions)

        prompt = [
            {
                "role": "system",
                "content": (
                    "你是荐股交易参数委员会主理人。你要整合所有成员意见，给出最终入场区间、"
                    "止损价、止盈/减仓位、有效时限和仓位修正。必须尊重量化基准，不能编造缺失数据。"
                    "如果分歧大或价格不确定，动作降级为观察。输出中文。"
                ),
            },
            {
                "role": "user",
                "content": (
                    f"量化基准：{json.dumps(baseline, ensure_ascii=False)}\n\n"
                    f"成员意见：{json.dumps([_model_dict(item) for item in opinions], ensure_ascii=False)}\n\n"
                    f"已知上下文：{shared_context}"
                ),
            },
        ]
        structured = bind_structured(self.deep_llm, CommitteeDecision, "交易参数委员会主理人")
        try:
            if structured is not None:
                return _invoke_structured_runnable(structured, prompt, "交易参数委员会主理人", CommitteeDecision)
            response = self.deep_llm.invoke(prompt)
            fallback = self._fallback_decision(recommendation, baseline, opinions)
            fallback.reasoning = str(getattr(response, "content", response))[:1200]
            return fallback
        except Exception as exc:
            fallback = self._fallback_decision(recommendation, baseline, opinions)
            fallback.reasoning = f"主理人模型整合失败，使用量化基准兜底：{exc}"
            return fallback

    def _fallback_decision(
        self,
        recommendation: Recommendation,
        baseline: dict[str, Any],
        opinions: list[CommitteeOpinion],
    ) -> CommitteeDecision:
        supportive = sum(1 for item in opinions if item.stance == "支持买入")
        negative = sum(1 for item in opinions if item.stance == "反对交易")
        if negative >= max(2, len(opinions) // 3):
            consensus = "弱"
            action = "观察"
        elif supportive >= max(2, int(len(opinions) * 0.6)):
            consensus = "强"
            action = recommendation.action
        else:
            consensus = "中"
            action = "观察" if recommendation.action == "买入" else recommendation.action
        dissenting = [
            f"{item.analyst}: {item.reasoning}"
            for item in opinions
            if item.stance != ("支持买入" if action == "买入" else "谨慎等待")
        ][:5]
        return CommitteeDecision(
            action=action,
            consensus=consensus,
            entry_low=baseline.get("entry_low"),
            entry_high=baseline.get("entry_high"),
            stop_loss=baseline.get("stop_loss"),
            take_profit=None,
            valid_until=str(baseline.get("valid_until") or ""),
            validity_window=str(baseline.get("validity_window") or ""),
            position_adjustment="沿用量化仓位；若共识弱则自动压缩仓位",
            no_trade_reason="" if action != "回避" else "团队意见不支持交易",
            dissenting_views=dissenting,
            reasoning="主理人以成员意见和量化基准为底线，给出兜底整合结论。",
        )

    def _apply_decision(
        self,
        recommendation: Recommendation,
        decision: CommitteeDecision,
        opinions: list[CommitteeOpinion],
        baseline: dict[str, Any],
        horizon: str,
    ) -> str:
        reference = _float_or_none(baseline.get("reference_price"))
        entry_low = _float_or_none(decision.entry_low)
        entry_high = _float_or_none(decision.entry_high)
        stop_loss = _float_or_none(decision.stop_loss)
        take_profit = _float_or_none(decision.take_profit)
        warning = ""

        valid_prices = self._valid_prices(reference, entry_low, entry_high, stop_loss, horizon)
        if not valid_prices:
            entry_low = baseline.get("entry_low")
            entry_high = baseline.get("entry_high")
            stop_loss = baseline.get("stop_loss")
            take_profit = None
            warning = f"{recommendation.symbol}: 交易参数委员会价格校验未通过，已回退量化基准"

        weak_consensus = decision.consensus == "弱" or len(decision.dissenting_views) >= max(2, len(opinions) // 3)
        if weak_consensus and decision.action == "买入":
            recommendation.action = "观察"
            recommendation.position = _format_position(_position_value(recommendation.position) * 0.5)
        else:
            recommendation.action = decision.action or recommendation.action
            if recommendation.action in {"观察", "回避"}:
                recommendation.position = _format_position(_position_value(recommendation.position) * 0.5)
            if recommendation.action == "回避":
                recommendation.position = "0.0%"

        backtest_gate = (recommendation.decision_adjustments or {}).get("backtest_gate") or {}
        if backtest_gate.get("force_avoid"):
            recommendation.action = "回避"
            recommendation.position = "0.0%"
            recommendation.no_trade_reason = (
                recommendation.no_trade_reason
                or "过拟合/稳定性风险过高，AFML硬闸门建议回避"
            )
        elif backtest_gate.get("force_observe") and recommendation.action == "买入":
            recommendation.action = "观察"
            recommendation.position = _format_position(_position_value(recommendation.position) * 0.5)
            recommendation.no_trade_reason = (
                recommendation.no_trade_reason
                or "回测质量不足，AFML硬闸门暂不支持直接买入"
            )

        recommendation.valid_until = str(decision.valid_until or baseline.get("valid_until") or recommendation.valid_until)
        recommendation.validity_window = str(decision.validity_window or baseline.get("validity_window") or recommendation.validity_window)
        recommendation.entry_price_range = (
            f"{_fmt_price(entry_low, reference)} - {_fmt_price(entry_high, reference)}"
            if entry_low is not None and entry_high is not None
            else str(baseline.get("entry_price_range") or recommendation.entry_price_range)
        )
        recommendation.stop_loss_price = (
            _fmt_price(stop_loss, reference)
            if stop_loss is not None
            else str(baseline.get("stop_loss_price") or recommendation.stop_loss_price)
        )
        recommendation.entry_plan = (
            f"团队共识{decision.consensus}：参考价约 {_fmt_price(reference, reference)}，"
            f"最终入场区间 {recommendation.entry_price_range}。{decision.reasoning}"
        )
        recommendation.stop_loss = (
            f"团队修正止损价 {recommendation.stop_loss_price}；若跌破该价或触发成员提出的失效条件，执行减仓/止损。"
        )
        if take_profit is not None:
            recommendation.take_profit = f"团队建议第一止盈/减仓参考 {_fmt_price(take_profit, reference)}；后续按趋势保护位跟踪。"
        gate_no_trade_reason = recommendation.no_trade_reason
        recommendation.committee_consensus = f"团队共识{decision.consensus}；{decision.position_adjustment}"
        recommendation.dissenting_views = list(decision.dissenting_views or [])
        recommendation.no_trade_reason = decision.no_trade_reason or gate_no_trade_reason or ""
        if recommendation.no_trade_reason:
            recommendation.main_risks.append(recommendation.no_trade_reason)
        return warning

    def _valid_prices(
        self,
        reference: float | None,
        entry_low: float | None,
        entry_high: float | None,
        stop_loss: float | None,
        horizon: str,
    ) -> bool:
        if reference is None:
            return entry_low is None and entry_high is None and stop_loss is None
        if entry_low is None or entry_high is None or stop_loss is None:
            return False
        if entry_low <= 0 or entry_high <= 0 or stop_loss <= 0:
            return False
        if entry_low > entry_high:
            return False
        if stop_loss >= entry_low:
            return False
        max_dev = _max_entry_deviation(horizon)
        if abs(entry_low / reference - 1.0) > max_dev or abs(entry_high / reference - 1.0) > max_dev:
            return False
        if stop_loss / reference < 0.45 or stop_loss / reference > 1.0:
            return False
        return True
