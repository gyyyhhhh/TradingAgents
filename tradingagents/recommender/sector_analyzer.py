from __future__ import annotations

from statistics import mean

from .schemas import Candidate


SECTOR_MAP = {
    "NVDA": "semiconductor", "AMD": "semiconductor", "AVGO": "semiconductor", "MU": "semiconductor",
    "MSFT": "software", "ORCL": "software", "CRM": "software", "NOW": "software",
    "AAPL": "consumer_tech", "TSLA": "ev", "AMZN": "internet", "GOOGL": "internet", "META": "internet",
    "JPM": "financials", "XOM": "energy", "LLY": "healthcare", "COST": "consumer",
    "600519.SS": "consumer_staples", "000858.SZ": "consumer_staples", "600887.SS": "consumer_staples",
    "300750.SZ": "battery_ev", "002594.SZ": "battery_ev", "000333.SZ": "home_appliance",
    "600036.SS": "financials", "601318.SS": "financials", "688981.SS": "semiconductor",
    "0700.HK": "internet", "9988.HK": "internet", "3690.HK": "internet", "1211.HK": "battery_ev",
    "SPY": "broad_market", "QQQ": "technology", "SMH": "semiconductor", "XLK": "technology",
    "XLF": "financials", "XLE": "energy", "XLV": "healthcare", "ASHR": "a_share",
    "BTC-USD": "crypto_major", "ETH-USD": "crypto_major", "SOL-USD": "crypto_l1", "BNB-USD": "crypto_exchange",
}


def sector_for_symbol(symbol: str) -> str:
    return SECTOR_MAP.get(str(symbol).upper(), "unknown")


def analyze_sectors(candidates: list[Candidate], market: str, horizon: str) -> dict:
    grouped: dict[str, list[float]] = {}
    for candidate in candidates:
        sector = candidate.sector or sector_for_symbol(candidate.symbol)
        candidate.sector = sector
        grouped.setdefault(sector, []).append(candidate.momentum_score + candidate.relative_strength_score)

    sectors = []
    for sector, values in grouped.items():
        base = mean(values) if values else 50.0
        score = max(0.0, min(100.0, base))
        sectors.append(
            {
                "sector": sector,
                "score": round(score, 2),
                "reason": "相对强度与动量合成评分" if sector != "unknown" else "缺少行业映射，按个股价格强弱估算",
            }
        )
    sectors.sort(key=lambda item: item["score"], reverse=True)
    market_regime = "risk_on" if sectors and sectors[0]["score"] >= 68 else "neutral"
    if sectors and sectors[0]["score"] < 45:
        market_regime = "risk_off"
    return {
        "market": market,
        "horizon": horizon,
        "market_regime": market_regime,
        "leading_sectors": sectors[:5],
        "lagging_sectors": [item["sector"] for item in sectors[-5:] if item["score"] < 50],
    }
