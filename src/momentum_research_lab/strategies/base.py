"""Typed strategy protocol; strategies are pure evaluators over immutable contexts."""

from __future__ import annotations

from typing import Protocol

from momentum_research_lab.strategies.context import StrategyContext
from momentum_research_lab.strategies.metadata import StrategyMetadata
from momentum_research_lab.strategies.results import StrategyDecision


class Strategy(Protocol):
    """Immutable strategy definition; evaluation must not mutate portfolio state."""

    metadata: StrategyMetadata
    implementation_version: str
    reference_id: str

    def evaluate(
        self,
        context: StrategyContext,
        parameters: tuple[tuple[str, object], ...],
        parameter_hash: str,
    ) -> StrategyDecision: ...
