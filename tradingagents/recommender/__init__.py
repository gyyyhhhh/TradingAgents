"""Adaptive stock recommendation layer built around the core TradingAgents graph."""

from .recommendation_pipeline import RecommendationPipeline
from .research_planner import plan_research

__all__ = ["RecommendationPipeline", "plan_research"]
