from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field


class RecommendationSymbolSnapshot(BaseModel):
    symbol: str
    action: str = "WATCH"
    rank: int | None = None
    final_score: float | None = None
    confidence: float | None = None
    recommended_position: float | None = None
    entry_price: float | None = None
    stop_loss: float | None = None
    take_profit: float | None = None
    sector: str = "unknown"
    reasons: list[str] = Field(default_factory=list)
    risk_flags: list[str] = Field(default_factory=list)
    source: dict[str, Any] = Field(default_factory=dict)


class RecommendationSnapshot(BaseModel):
    run_id: str
    trade_date: str
    market: str
    universe: str = ""
    model_version: str = "unknown"
    horizon: str = ""
    risk_level: str = ""
    symbols: list[RecommendationSymbolSnapshot]
    metadata: dict[str, Any] = Field(default_factory=dict)


class PricePoint(BaseModel):
    date: str
    close: float
    high: float | None = None
    low: float | None = None
    open: float | None = None
    volume: float | None = None


class RecommendationOutcome(BaseModel):
    symbol: str
    trade_date: str
    action: str
    rank: int | None = None
    final_score: float | None = None
    confidence: float | None = None
    recommended_position: float | None = None
    sector: str = "unknown"
    entry_price: float | None = None
    evaluation_date: str | None = None
    return_1d: float | None = None
    return_5d: float | None = None
    return_10d: float | None = None
    return_20d: float | None = None
    benchmark_symbol: str | None = None
    benchmark_return_1d: float | None = None
    benchmark_return_5d: float | None = None
    benchmark_return_10d: float | None = None
    benchmark_return_20d: float | None = None
    excess_return_1d: float | None = None
    excess_return_5d: float | None = None
    excess_return_10d: float | None = None
    excess_return_20d: float | None = None
    benchmark_return: float | None = None
    excess_return: float | None = None
    max_favorable_excursion: float | None = None
    max_adverse_excursion: float | None = None
    stop_loss_hit: bool = False
    take_profit_hit: bool = False
    outperformed_benchmark: bool | None = None
    afml_gate_active: bool = False
    afml_gate_reason: str = ""
    portfolio_position_before: float | None = None
    portfolio_position_after: float | None = None
    portfolio_scaled: bool = False
    portfolio_scale: float | None = None
    missing_price_data: bool = False
    missing_reason: str = ""


class PerformanceSummary(BaseModel):
    run_id: str
    trade_date: str
    market: str
    benchmark_symbol: str
    total_recommendations: int
    evaluated_recommendations: int
    missing_price_data: int
    win_rate_5d: float | None = None
    win_rate_20d: float | None = None
    avg_return_5d: float | None = None
    avg_return_20d: float | None = None
    avg_excess_return_20d: float | None = None
    stop_loss_hit_rate: float | None = None
    take_profit_hit_rate: float | None = None
    by_action: dict[str, dict[str, Any]] = Field(default_factory=dict)
    by_score_bucket: dict[str, dict[str, Any]] = Field(default_factory=dict)
    by_sector: dict[str, dict[str, Any]] = Field(default_factory=dict)
    by_afml_gate: dict[str, dict[str, Any]] = Field(default_factory=dict)
    by_portfolio_scaled: dict[str, dict[str, Any]] = Field(default_factory=dict)
    outcomes: list[RecommendationOutcome] = Field(default_factory=list)
