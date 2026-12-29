"""Adapters for accepted Stage 6.3 execution-cost terms."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal, localcontext

from momentum_research_lab.domain.enums import OrderSide
from momentum_research_lab.domain.identifiers import InstrumentId
from momentum_research_lab.domain.primitives import Currency, Money, Price, Quantity, TimestampNs
from momentum_research_lab.execution.costs.base import CostStatus
from momentum_research_lab.execution.costs.cost_models import (
    ExecutionCostEngine,
    ExecutionCostTerms,
)
from momentum_research_lab.optimization.constraints import (
    AllocationWeight,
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



@dataclass(frozen=True, slots=True)
class InstrumentReferencePrice:
    """Point-in-time reference price used only to estimate a simulated transition cost."""

    instrument_id: InstrumentId
    price: Price
    quote_currency: Currency
    observed_at: TimestampNs
    available_at: TimestampNs
    source_reference: str

    def __post_init__(self) -> None:
        if self.price.amount <= 0:
            raise ValueError("transition reference price must be positive")
        if self.available_at.value < self.observed_at.value:
            raise ValueError("reference price availability cannot precede observation")
        if not self.source_reference.strip():
            raise ValueError("reference price requires source provenance")


class Stage6TransitionCostModel:
    """Candidate-dependent transition cost estimator backed by Stage 6.3."""

    def __init__(
        self,
        engine: ExecutionCostEngine,
        reference_prices: tuple[InstrumentReferencePrice, ...],
    ) -> None:
        instrument_ids = tuple(item.instrument_id for item in reference_prices)
        if len(instrument_ids) != len(set(instrument_ids)):
            raise ValueError("transition reference prices must have unique instruments")
        self._engine = engine
        self._reference_prices = {
            item.instrument_id: item for item in reference_prices
        }

    @property
    def model_identity(self) -> tuple[str, str, str, str]:
        return (
            self._engine.model_id,
            self._engine.model_version,
            self._engine.scenario_id,
            self._engine.scenario_configuration_hash,
        )

    @property
    def reference_prices(self) -> tuple[InstrumentReferencePrice, ...]:
        return tuple(
            self._reference_prices[instrument_id]
            for instrument_id in sorted(self._reference_prices, key=str)
        )

    def estimate(
        self,
        target_weights: tuple[AllocationWeight, ...],
        current_weights: tuple[AllocationWeight, ...],
        nav: Money,
        *,
        decision_timestamp: TimestampNs,
    ) -> TransitionCostEstimate:
        """Estimate costs for this candidate allocation without creating simulated fills."""
        if nav.amount <= 0:
            raise ValueError("transition cost estimation requires positive NAV")
        target = {item.instrument_id: item.weight for item in target_weights}
        current = {item.instrument_id: item.weight for item in current_weights}
        if len(target) != len(target_weights) or len(current) != len(current_weights):
            raise ValueError("transition weight vectors must have unique instruments")
        terms_by_instrument: list[tuple[InstrumentId, ExecutionCostTerms]] = []
        zero_costs: list[InstrumentTransitionCost] = []
        for instrument_id in sorted(set(target) | set(current), key=str):
            with localcontext() as context:
                context.prec = 34
                delta = target.get(instrument_id, Decimal(0)) - current.get(
                    instrument_id, Decimal(0)
                )
            if delta == 0:
                zero_costs.append(
                    InstrumentTransitionCost(instrument_id, Money(Decimal(0), nav.currency))
                )
                continue
            reference = self._reference_prices.get(instrument_id)
            if reference is None:
                raise ValueError(
                    f"reference price is missing for traded instrument {instrument_id}"
                )
            if (
                reference.observed_at.value > decision_timestamp.value
                or reference.available_at.value > decision_timestamp.value
            ):
                raise ValueError("transition reference price is unavailable at decision time")
            if reference.quote_currency != nav.currency:
                raise ValueError("transition reference price currency differs from NAV currency")
            with localcontext() as context:
                context.prec = 34
                notional = abs(delta) * nav.amount
                quantity = notional / reference.price.amount
            if not quantity.is_finite() or quantity <= 0:
                raise ValueError("candidate transition quantity must be finite and positive")
            side = OrderSide.BUY if delta > 0 else OrderSide.SELL
            terms = self._engine.calculate_fill_terms(
                side=side,
                quantity=Quantity(quantity),
                reference_price=reference.price,
                currency=nav.currency,
            )
            terms_by_instrument.append((instrument_id, terms))
        if not terms_by_instrument:
            return TransitionCostEstimate(
                Money(Decimal(0), nav.currency),
                self._engine.model_id,
                self._engine.model_version,
                self._engine.scenario_id,
                self._engine.scenario_configuration_hash,
                tuple(zero_costs),
            )
        estimate = transition_cost_estimate_from_stage6_terms(tuple(terms_by_instrument))
        return TransitionCostEstimate(
            estimate.amount,
            estimate.model_id,
            estimate.model_version,
            estimate.scenario_id,
            estimate.configuration_hash,
            estimate.instrument_costs + tuple(zero_costs),
        )
