"""Canonical deterministic signal aggregation."""
from __future__ import annotations

from momentum_research_lab.domain.enums import SignalDirection
from momentum_research_lab.domain.identifiers import InstrumentId
from momentum_research_lab.strategies.portfolio.completeness import (
    InstrumentEvaluation,
    InstrumentEvaluationStatus,
)


def valid_long_instruments(
    evaluations: tuple[InstrumentEvaluation, ...],
) -> tuple[InstrumentId, ...]:
    """Return valid LONG instruments only, in canonical order."""
    return tuple(
        sorted(
            (item.instrument_id for item in evaluations
             if item.status is InstrumentEvaluationStatus.VALID_LONG
             and item.decision is not None
             and item.decision.signal_direction is SignalDirection.LONG),
            key=str,
        )
    )
