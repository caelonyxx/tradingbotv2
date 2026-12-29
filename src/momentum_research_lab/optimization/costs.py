"""Adapters for accepted Stage 6.3 execution-cost terms."""

from __future__ import annotations

from decimal import Decimal

from momentum_research_lab.domain.identifiers import InstrumentId
from momentum_research_lab.domain.primitives import Money
from momentum_research_lab.execution.costs.base import CostStatus
from momentum_research_lab.execution.costs.cost_models import ExecutionCostTerms
from momentum_research_lab.optimization.constraints import (
    InstrumentTransitionCost,
    TransitionCostEstimate,
)


def transition_cost_estimate_from_stage6_terms(
    instrument_terms: tuple[tuple[InstrumentId, ExecutionCostTerms], ...],
) -> TransitionCostEstimate:
    """Aggregate modeled Stage 6.3 terms without substituting unavailable components."""
    if not instrument_terms:
        raise ValueError("at least one Stage 6.3 instrument cost estimate is required")
    instrument_ids = tuple(instrument_id for instrument_id, _ in instrument_terms)
    if len(instrument_ids) != len(set(instrument_ids)):
        raise ValueError("Stage 6.3 terms must contain one estimate per instrument")
    first = instrument_terms[0][1]
    identity = (
        first.model_id,
        first.model_version,
        first.scenario_id,
        first.scenario_configuration_hash,
    )
    costs: list[InstrumentTransitionCost] = []
    for instrument_id, terms in instrument_terms:
        if (
            terms.model_id,
            terms.model_version,
            terms.scenario_id,
            terms.scenario_configuration_hash,
        ) != identity:
            raise ValueError("Stage 6.3 cost model and scenario identity must match")
        components = (terms.spread, terms.slippage, terms.market_impact, terms.commission)
        if any(
            component.status in (CostStatus.UNAVAILABLE, CostStatus.UNMODELED)
            or component.amount is None
            for component in components
        ):
            raise ValueError("Stage 6.3 contains unavailable or unmodeled cost components")
        currency = terms.commission.currency
        if any(component.currency != currency for component in components):
            raise ValueError("Stage 6.3 cost component currencies must match")
        amount = sum(
            (component.amount for component in components if component.amount is not None),
            Decimal(0),
        )
        costs.append(InstrumentTransitionCost(instrument_id, Money(amount, currency)))
    total = sum((item.amount.amount for item in costs), Decimal(0))
    return TransitionCostEstimate(
        Money(total, costs[0].amount.currency),
        identity[0],
        identity[1],
        identity[2],
        identity[3],
        tuple(costs),
    )
