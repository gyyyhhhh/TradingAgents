from __future__ import annotations

from collections import defaultdict

from .agent_registry import AGENT_REGISTRY
from .schemas import AgentPlan, MarketContext


def _allowed_by_asset(context: MarketContext, asset_classes: tuple[str, ...]) -> bool:
    if context.asset_class in asset_classes:
        return True
    if context.crypto_related_equity and "crypto" in asset_classes:
        return True
    return False


def _weight_for_context(agent: str, base: float, context: MarketContext) -> float:
    weight = base
    if context.market == "a_share" and agent in {"capital_flow_analyst", "sector_rotation_strategist"}:
        weight += 0.06
    if context.market == "crypto" and agent in {"liquidation_microstructure_analyst", "onchain_stablecoin_flow_analyst"}:
        weight += 0.08
    if context.horizon in {"medium_term", "long_term"} and agent in {
        "smc_orderflow_analyst", "harmonic_pattern_analyst", "elliott_wave_analyst",
    }:
        weight = min(weight, 0.05)
    if context.asset_class in {"etf", "index"} and agent == "fundamentals_analyst":
        return 0.0
    return round(max(0.0, weight), 4)


def plan_research(context: MarketContext) -> AgentPlan:
    selected: list[str] = []
    skipped: dict[str, str] = {}
    weights: dict[str, float] = {}
    layers: dict[str, list[str]] = defaultdict(list)

    for name, spec in AGENT_REGISTRY.items():
        if not _allowed_by_asset(context, spec.asset_classes):
            skipped[name] = f"asset_class {context.asset_class} 不适用"
            continue
        if context.market not in spec.markets and "global" not in spec.markets:
            skipped[name] = f"market {context.market} 不适用"
            continue
        if context.horizon not in spec.horizons:
            skipped[name] = f"horizon {context.horizon} 不适用"
            continue
        missing = [key for key in spec.requires if not context.data_available.get(key, False)]
        if missing:
            skipped[name] = f"缺少数据: {', '.join(missing)}"
            continue
        if context.research_mode == "stock_pick" and name in {"stock_screener", "factor_researcher"}:
            pass
        elif name in {"stock_screener", "factor_researcher"} and context.research_mode != "stock_pick":
            skipped[name] = "非荐股模式不调用股票筛选层"
            continue
        weight = _weight_for_context(name, spec.default_weight, context)
        if weight <= 0:
            skipped[name] = "当前资产类型权重为 0"
            continue
        selected.append(name)
        weights[name] = weight
        layers[spec.layer].append(name)

    if context.research_mode == "stock_pick":
        for required in ("stock_screener", "factor_researcher"):
            if required not in selected and required not in skipped:
                skipped[required] = "荐股模式需要该角色，但前置条件不满足"

    if context.market != "crypto" and not context.crypto_related_equity:
        skipped["onchain_stablecoin_flow_analyst"] = "非加密/加密相关标的，硬性禁用"
        skipped["liquidation_microstructure_analyst"] = "非加密/期货/永续市场，硬性禁用"

    return AgentPlan(
        selected_agents=selected,
        skipped_agents=skipped,
        agent_weights=weights,
        layers=dict(layers),
    )
