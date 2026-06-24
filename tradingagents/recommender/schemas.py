from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any


@dataclass
class MarketContext:
    market: str
    asset_class: str
    research_mode: str
    horizon: str
    universe: str
    data_available: dict[str, bool]
    crypto_related_equity: bool = False

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class AgentPlan:
    selected_agents: list[str]
    skipped_agents: dict[str, str]
    agent_weights: dict[str, float]
    layers: dict[str, list[str]] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class Candidate:
    symbol: str
    sector: str = "unknown"
    source: str = ""
    last_price: float | None = None
    liquidity_score: float = 0.0
    momentum_score: float = 0.0
    relative_strength_score: float = 0.0
    capital_flow_score: float = 0.0
    quality_score: float = 0.0
    growth_score: float = 0.0
    valuation_score: float = 0.0
    factor_score: float = 0.0
    sector_score: float = 0.0
    pre_score: float = 0.0
    volatility: float | None = None
    max_drawdown: float | None = None
    ret_20d: float | None = None
    ret_60d: float | None = None
    reasons: list[str] = field(default_factory=list)
    risks: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class DeepResearchResult:
    symbol: str
    mode: str
    signal: str = ""
    final_decision: str = ""
    trader_plan: str = ""
    report_dir: str = ""
    markdown: str = ""
    docx: str = ""
    error: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class Recommendation:
    rank: int
    symbol: str
    action: str
    position: str
    confidence: float
    final_score: float
    time_horizon: str
    validity_window: str
    valid_until: str
    reference_price: float | None
    entry_price_range: str
    stop_loss_price: str
    entry_plan: str
    stop_loss: str
    take_profit: str
    core_reasons: list[str]
    main_risks: list[str]
    invalid_conditions: list[str]
    report_dir: str = ""
    committee_consensus: str = ""
    committee_opinions: list[dict[str, Any]] = field(default_factory=list)
    price_basis: dict[str, Any] = field(default_factory=dict)
    dissenting_views: list[str] = field(default_factory=list)
    no_trade_reason: str = ""
    decision_adjustments: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)
