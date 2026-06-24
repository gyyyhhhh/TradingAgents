from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class AgentSpec:
    name: str
    label: str
    layer: str
    asset_classes: tuple[str, ...]
    markets: tuple[str, ...]
    horizons: tuple[str, ...]
    requires: tuple[str, ...] = ()
    default_weight: float = 0.05
    source: str = "TradingAgents"


ALL_MARKETS = ("a_share", "us_equity", "hk_equity", "etf", "index", "crypto", "global")
ALL_HORIZONS = ("intraday", "swing", "medium_term", "long_term")


AGENT_REGISTRY: dict[str, AgentSpec] = {
    "macro_analyst": AgentSpec(
        "macro_analyst", "宏观分析师", "top_down",
        ("equity", "etf", "index", "crypto"), ALL_MARKETS, ALL_HORIZONS,
        ("macro_data",), 0.12, "Vibe-Trading macro-analysis",
    ),
    "economic_cycle_analyst": AgentSpec(
        "economic_cycle_analyst", "经济周期分析师", "top_down",
        ("equity", "etf", "index"), ("a_share", "us_equity", "hk_equity", "etf", "index", "global"),
        ("swing", "medium_term", "long_term"), ("macro_data",), 0.10, "Vibe-Trading macro/rates desk",
    ),
    "capital_flow_analyst": AgentSpec(
        "capital_flow_analyst", "资金流分析师", "top_down",
        ("equity", "etf", "index", "crypto"), ALL_MARKETS, ALL_HORIZONS,
        ("ohlcv",), 0.14, "Vibe-Trading flow research",
    ),
    "sector_analyst": AgentSpec(
        "sector_analyst", "板块/行业分析师", "top_down",
        ("equity", "etf", "index", "crypto"), ALL_MARKETS, ("swing", "medium_term", "long_term"),
        ("sector_data",), 0.10, "Vibe-Trading sector research",
    ),
    "sector_prosperity_analyst": AgentSpec(
        "sector_prosperity_analyst", "行业景气度分析师", "top_down",
        ("equity", "etf"), ("a_share", "us_equity", "hk_equity", "etf", "global"),
        ("medium_term", "long_term"), ("sector_data",), 0.10, "Vibe-Trading sector prosperity",
    ),
    "sector_rotation_strategist": AgentSpec(
        "sector_rotation_strategist", "板块轮动策略师", "top_down",
        ("equity", "etf", "index", "crypto"), ALL_MARKETS, ALL_HORIZONS,
        ("ohlcv",), 0.12, "Vibe-Trading sector-rotation",
    ),
    "stock_screener": AgentSpec(
        "stock_screener", "股票筛选器", "universe",
        ("equity", "etf", "crypto"), ("a_share", "us_equity", "hk_equity", "etf", "crypto"),
        ALL_HORIZONS, ("ohlcv",), 0.10, "Vibe-Trading quant_strategy_desk screening",
    ),
    "factor_researcher": AgentSpec(
        "factor_researcher", "因子研究员", "universe",
        ("equity", "etf", "crypto"), ("a_share", "us_equity", "hk_equity", "etf", "crypto"),
        ALL_HORIZONS, ("ohlcv",), 0.12, "Vibe-Trading factor-research / Alpha Zoo",
    ),
    "strategy_backtester": AgentSpec(
        "strategy_backtester", "策略回测员", "universe",
        ("equity", "etf", "crypto"), ("a_share", "us_equity", "hk_equity", "etf", "crypto"),
        ALL_HORIZONS, ("ohlcv",), 0.08, "Vibe-Trading backtest engines",
    ),
    "market_analyst": AgentSpec(
        "market_analyst", "市场技术分析师", "core",
        ("equity", "etf", "index", "crypto"), ALL_MARKETS, ALL_HORIZONS,
        ("ohlcv",), 0.12, "TradingAgents core",
    ),
    "sentiment_analyst": AgentSpec(
        "sentiment_analyst", "情绪分析师", "core",
        ("equity", "etf", "index", "crypto"), ALL_MARKETS, ALL_HORIZONS,
        (), 0.06, "TradingAgents core",
    ),
    "news_analyst": AgentSpec(
        "news_analyst", "新闻催化分析师", "core",
        ("equity", "etf", "index", "crypto"), ALL_MARKETS, ALL_HORIZONS,
        (), 0.07, "TradingAgents core",
    ),
    "fundamentals_analyst": AgentSpec(
        "fundamentals_analyst", "基本面分析师", "core",
        ("equity",), ("a_share", "us_equity", "hk_equity"),
        ("swing", "medium_term", "long_term"), ("fundamentals",), 0.14, "TradingAgents core",
    ),
    "liquidation_microstructure_analyst": AgentSpec(
        "liquidation_microstructure_analyst", "爆仓热力/市场微观结构分析师",
        "specialist", ("crypto",), ("crypto",), ("intraday", "swing"),
        ("open_interest", "funding_rate", "liquidation_heatmap"), 0.13,
        "Vibe-Trading liquidation-heatmap / funding-basis",
    ),
    "onchain_stablecoin_flow_analyst": AgentSpec(
        "onchain_stablecoin_flow_analyst", "链上资金/稳定币流动性分析师",
        "specialist", ("crypto",), ("crypto",), ALL_HORIZONS,
        ("onchain_data", "stablecoin_flow"), 0.13,
        "Vibe-Trading onchain-analysis / stablecoin-flow",
    ),
    "smc_orderflow_analyst": AgentSpec(
        "smc_orderflow_analyst", "聪明钱/订单流分析师", "specialist",
        ("equity", "etf", "index", "crypto"), ALL_MARKETS, ("intraday", "swing"),
        ("ohlcv",), 0.07, "Vibe-Trading smc",
    ),
    "harmonic_pattern_analyst": AgentSpec(
        "harmonic_pattern_analyst", "谐波形态分析师", "specialist",
        ("equity", "etf", "index", "crypto"), ALL_MARKETS, ("intraday", "swing"),
        ("ohlcv",), 0.03, "Vibe-Trading harmonic",
    ),
    "elliott_wave_analyst": AgentSpec(
        "elliott_wave_analyst", "艾略特波浪分析师", "specialist",
        ("equity", "etf", "index", "crypto"), ALL_MARKETS, ("intraday", "swing", "medium_term"),
        ("ohlcv",), 0.04, "Vibe-Trading elliott-wave",
    ),
}


CORE_TO_TRADINGAGENTS = {
    "market_analyst": "market",
    "sentiment_analyst": "social",
    "news_analyst": "news",
    "fundamentals_analyst": "fundamentals",
}


CRYPTO_RELATED_EQUITIES = {
    "COIN", "MSTR", "MARA", "RIOT", "CLSK", "HUT", "BITF", "IREN",
    "IBIT", "FBTC", "BITB", "ARKB", "GBTC", "ETHE", "ETHA",
}
