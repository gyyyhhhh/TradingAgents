from __future__ import annotations

from .price_loader import PriceLoader
from .schemas import PricePoint


DEFAULT_BENCHMARKS = {
    "us": "SPY",
    "us_equity": "SPY",
    "stock": "SPY",
    "etf_beta": "SPY",
    "cn": "000300.SH",
    "a_share": "000300.SH",
    "china": "000300.SH",
    "crypto": "BTC",
}


def default_benchmark_for_market(market: str) -> str:
    key = str(market or "").strip().lower()
    return DEFAULT_BENCHMARKS.get(key, "SPY")


def _first_index_on_or_after(points: list[PricePoint], trade_date: str) -> int | None:
    for index, point in enumerate(points):
        if point.date >= trade_date:
            return index
    return None


def horizon_returns(points: list[PricePoint], trade_date: str, horizons: tuple[int, ...] = (1, 5, 10, 20)) -> dict[int, float | None]:
    if not points:
        return {horizon: None for horizon in horizons}
    start_index = _first_index_on_or_after(points, trade_date)
    if start_index is None:
        return {horizon: None for horizon in horizons}
    start_price = points[start_index].close
    if start_price == 0:
        return {horizon: None for horizon in horizons}
    returns: dict[int, float | None] = {}
    for horizon in horizons:
        target_index = start_index + horizon
        if target_index >= len(points):
            returns[horizon] = None
        else:
            returns[horizon] = points[target_index].close / start_price - 1.0
    return returns


class BenchmarkCalculator:
    def __init__(self, price_loader: PriceLoader):
        self.price_loader = price_loader

    def calculate(
        self,
        *,
        market: str,
        trade_date: str,
        benchmark_symbol: str | None = None,
    ) -> tuple[str, dict[int, float | None]]:
        symbol = benchmark_symbol or default_benchmark_for_market(market)
        points = self.price_loader.load_prices(symbol, start_date=trade_date)
        return symbol, horizon_returns(points, trade_date)
