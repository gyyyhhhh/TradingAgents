from __future__ import annotations

from .market_context_router import MARKET_ALIASES


DEFAULT_UNIVERSES = {
    "us_equity": [
        "NVDA", "MSFT", "AAPL", "AMZN", "GOOGL", "META", "AVGO", "AMD",
        "TSLA", "JPM", "COST", "LLY", "NFLX", "ORCL", "MU", "QQQ",
    ],
    "a_share": [
        "600519.SS", "300750.SZ", "000858.SZ", "002594.SZ", "601318.SS",
        "600036.SS", "000333.SZ", "600900.SS", "688981.SS", "300760.SZ",
        "600276.SS", "601012.SS", "000651.SZ", "600030.SS",
    ],
    "hk_equity": [
        "0700.HK", "9988.HK", "3690.HK", "1810.HK", "1211.HK", "0939.HK",
        "1299.HK", "2318.HK", "0883.HK", "0388.HK",
    ],
    "etf": ["SPY", "QQQ", "DIA", "IWM", "SMH", "XLK", "XLF", "XLE", "XLV", "GLD", "TLT", "ASHR"],
    "crypto": ["BTC-USD", "ETH-USD", "SOL-USD", "BNB-USD"],
}


def _clean_symbol(symbol: str) -> str:
    return str(symbol or "").strip().upper()


def build_universe(market: str, universe: str = "", limit: int = 40) -> list[str]:
    normalized_market = MARKET_ALIASES.get(str(market or "us_equity").lower(), str(market or "us_equity").lower())
    if universe:
        raw = [item.strip() for item in str(universe).replace("\n", ",").split(",")]
        symbols = [_clean_symbol(item) for item in raw if item.strip()]
    else:
        symbols = list(DEFAULT_UNIVERSES.get(normalized_market, DEFAULT_UNIVERSES["us_equity"]))
    clean: list[str] = []
    seen: set[str] = set()
    for symbol in symbols:
        if not symbol or symbol in seen:
            continue
        if all(ch.isalnum() or ch in "._-^=" for ch in symbol):
            clean.append(symbol)
            seen.add(symbol)
    return clean[: max(1, int(limit or 40))]
