from __future__ import annotations

from .benchmark_calculator import BenchmarkCalculator
from .price_loader import PriceLoader
from .schemas import PricePoint, RecommendationOutcome, RecommendationSnapshot, RecommendationSymbolSnapshot


HORIZONS = (1, 5, 10, 20)


def _first_index_on_or_after(points: list[PricePoint], trade_date: str) -> int | None:
    for index, point in enumerate(points):
        if point.date >= trade_date:
            return index
    return None


def _action_is_inverse(action: str) -> bool:
    return str(action or "").upper() in {"AVOID", "SELL", "SHORT", "REDUCE"}


def _raw_returns(points: list[PricePoint], start_index: int, entry_price: float) -> dict[int, float | None]:
    values: dict[int, float | None] = {}
    for horizon in HORIZONS:
        target_index = start_index + horizon
        if target_index >= len(points) or entry_price == 0:
            values[horizon] = None
        else:
            values[horizon] = points[target_index].close / entry_price - 1.0
    return values


def _excursions(points: list[PricePoint], start_index: int, entry_price: float) -> tuple[float | None, float | None]:
    if entry_price == 0:
        return None, None
    end_index = min(len(points), start_index + max(HORIZONS) + 1)
    window = points[start_index:end_index]
    if not window:
        return None, None
    highest = max((point.high if point.high is not None else point.close) for point in window)
    lowest = min((point.low if point.low is not None else point.close) for point in window)
    return highest / entry_price - 1.0, lowest / entry_price - 1.0


def _stop_hit(item: RecommendationSymbolSnapshot, points: list[PricePoint], start_index: int) -> bool:
    if item.stop_loss is None:
        return False
    end_index = min(len(points), start_index + max(HORIZONS) + 1)
    return any((point.low if point.low is not None else point.close) <= item.stop_loss for point in points[start_index:end_index])


def _take_profit_hit(item: RecommendationSymbolSnapshot, points: list[PricePoint], start_index: int) -> bool:
    if item.take_profit is None:
        return False
    end_index = min(len(points), start_index + max(HORIZONS) + 1)
    return any((point.high if point.high is not None else point.close) >= item.take_profit for point in points[start_index:end_index])


def _excess_return(action: str, raw_return: float | None, benchmark_return: float | None) -> float | None:
    if raw_return is None or benchmark_return is None:
        return None
    if _action_is_inverse(action):
        return benchmark_return - raw_return
    return raw_return - benchmark_return


def _outperformed(action: str, raw_return: float | None, benchmark_return: float | None) -> bool | None:
    if raw_return is None or benchmark_return is None:
        return None
    if _action_is_inverse(action):
        return raw_return < benchmark_return
    return raw_return > benchmark_return


class OutcomeCalculator:
    def __init__(self, price_loader: PriceLoader, benchmark_calculator: BenchmarkCalculator | None = None):
        self.price_loader = price_loader
        self.benchmark_calculator = benchmark_calculator or BenchmarkCalculator(price_loader)

    def evaluate_snapshot(
        self,
        snapshot: RecommendationSnapshot,
        *,
        benchmark_symbol: str | None = None,
    ) -> tuple[str, list[RecommendationOutcome]]:
        benchmark, benchmark_returns = self.benchmark_calculator.calculate(
            market=snapshot.market,
            trade_date=snapshot.trade_date,
            benchmark_symbol=benchmark_symbol,
        )
        outcomes = [
            self.evaluate_symbol(snapshot, item, benchmark, benchmark_returns)
            for item in snapshot.symbols
        ]
        return benchmark, outcomes

    def evaluate_symbol(
        self,
        snapshot: RecommendationSnapshot,
        item: RecommendationSymbolSnapshot,
        benchmark_symbol: str,
        benchmark_returns: dict[int, float | None],
    ) -> RecommendationOutcome:
        points = self.price_loader.load_prices(item.symbol, start_date=snapshot.trade_date)
        start_index = _first_index_on_or_after(points, snapshot.trade_date)
        if start_index is None:
            return RecommendationOutcome(
                symbol=item.symbol,
                trade_date=snapshot.trade_date,
                action=item.action,
                rank=item.rank,
                final_score=item.final_score,
                confidence=item.confidence,
                recommended_position=item.recommended_position,
                sector=item.sector,
                benchmark_symbol=benchmark_symbol,
                missing_price_data=True,
                missing_reason="no price data on or after trade_date",
            )
        entry_price = item.entry_price or points[start_index].close
        returns = _raw_returns(points, start_index, entry_price)
        mfe, mae = _excursions(points, start_index, entry_price)
        excess = {horizon: _excess_return(item.action, returns[horizon], benchmark_returns.get(horizon)) for horizon in HORIZONS}
        available_horizons = [horizon for horizon in HORIZONS if start_index + horizon < len(points)]
        evaluation_index = start_index + max(available_horizons) if available_horizons else start_index
        return RecommendationOutcome(
            symbol=item.symbol,
            trade_date=snapshot.trade_date,
            action=item.action,
            rank=item.rank,
            final_score=item.final_score,
            confidence=item.confidence,
            recommended_position=item.recommended_position,
            sector=item.sector,
            entry_price=entry_price,
            evaluation_date=points[evaluation_index].date,
            return_1d=returns[1],
            return_5d=returns[5],
            return_10d=returns[10],
            return_20d=returns[20],
            benchmark_symbol=benchmark_symbol,
            benchmark_return_1d=benchmark_returns.get(1),
            benchmark_return_5d=benchmark_returns.get(5),
            benchmark_return_10d=benchmark_returns.get(10),
            benchmark_return_20d=benchmark_returns.get(20),
            excess_return_1d=excess[1],
            excess_return_5d=excess[5],
            excess_return_10d=excess[10],
            excess_return_20d=excess[20],
            benchmark_return=benchmark_returns.get(20),
            excess_return=excess[20],
            max_favorable_excursion=mfe,
            max_adverse_excursion=mae,
            stop_loss_hit=_stop_hit(item, points, start_index),
            take_profit_hit=_take_profit_hit(item, points, start_index),
            outperformed_benchmark=_outperformed(item.action, returns[20], benchmark_returns.get(20)),
            missing_price_data=returns[20] is None,
            missing_reason="" if returns[20] is not None else "not enough future price data for 20d horizon",
        )
