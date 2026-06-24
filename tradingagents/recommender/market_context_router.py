from __future__ import annotations

from .agent_registry import CRYPTO_RELATED_EQUITIES
from .schemas import MarketContext


MARKET_ALIASES = {
    "cn": "a_share",
    "a": "a_share",
    "a_share": "a_share",
    "china": "a_share",
    "us": "us_equity",
    "usa": "us_equity",
    "us_equity": "us_equity",
    "hk": "hk_equity",
    "hk_equity": "hk_equity",
    "etf": "etf",
    "index": "index",
    "crypto": "crypto",
}

HORIZON_ALIASES = {
    "day": "intraday",
    "intraday": "intraday",
    "short": "swing",
    "mid_short": "swing",
    "swing": "swing",
    "medium": "medium_term",
    "medium_term": "medium_term",
    "long": "long_term",
    "long_term": "long_term",
}


def infer_asset_class(market: str, universe: str = "") -> str:
    if market == "crypto":
        return "crypto"
    if market == "etf":
        return "etf"
    if market == "index":
        return "index"
    return "equity"


def is_crypto_related_universe(universe: str) -> bool:
    symbols = {item.strip().upper() for item in str(universe or "").replace("\n", ",").split(",") if item.strip()}
    return bool(symbols & CRYPTO_RELATED_EQUITIES)


def default_data_available(market: str, asset_class: str, data_available: dict | None = None) -> dict[str, bool]:
    data = {
        "ohlcv": True,
        "fundamentals": asset_class == "equity",
        "sector_data": asset_class in {"equity", "etf", "index"},
        "capital_flow": True,
        "macro_data": True,
        "onchain_data": False,
        "stablecoin_flow": False,
        "open_interest": False,
        "funding_rate": False,
        "liquidation_heatmap": False,
        "orderbook": False,
    }
    if data_available:
        data.update({str(key): bool(value) for key, value in data_available.items()})
    if market == "crypto":
        data["open_interest"] = True
        data["funding_rate"] = True
    if market != "crypto":
        for key in ("onchain_data", "stablecoin_flow", "open_interest", "funding_rate", "liquidation_heatmap"):
            data[key] = False
    return data


def build_market_context(
    market: str,
    asset_class: str | None = None,
    research_mode: str = "stock_pick",
    horizon: str = "swing",
    universe: str = "",
    data_available: dict | None = None,
) -> MarketContext:
    normalized_market = MARKET_ALIASES.get(str(market or "us").strip().lower(), str(market or "us_equity").strip().lower())
    normalized_horizon = HORIZON_ALIASES.get(str(horizon or "swing").strip().lower(), str(horizon or "swing").strip().lower())
    normalized_asset = str(asset_class or infer_asset_class(normalized_market, universe)).strip().lower()
    crypto_related = normalized_asset == "crypto" or is_crypto_related_universe(universe)
    data = default_data_available(normalized_market, normalized_asset, data_available)
    return MarketContext(
        market=normalized_market,
        asset_class=normalized_asset,
        research_mode=str(research_mode or "stock_pick").strip().lower(),
        horizon=normalized_horizon,
        universe=str(universe or "").strip(),
        data_available=data,
        crypto_related_equity=crypto_related,
    )
