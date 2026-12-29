"""Tests for candidate-dependent Stage 6.3 transition cost estimation."""

from dataclasses import dataclass
from decimal import Decimal

import pytest

from momentum_research_lab.domain.enums import OrderSide
from momentum_research_lab.domain.identifiers import InstrumentId
from momentum_research_lab.domain.primitives import Currency, Money, Price, TimestampNs
from momentum_research_lab.execution.costs.base import CostStatus, PriceAdjustmentResult
from momentum_research_lab.execution.costs.commission import BpsCommissionModel
from momentum_research_lab.execution.costs.cost_models import ExecutionCostEngine
from momentum_research_lab.execution.costs.market_impact import NoMarketImpactAssumption
from momentum_research_lab.execution.costs.slippage import FixedAdverseSlippageModel
from momentum_research_lab.execution.costs.spread import UnavailableSpreadModel
from momentum_research_lab.optimization.constraints import AllocationWeight, InstrumentTransitionCost
from momentum_research_lab.optimization.costs import (
    InstrumentReferencePrice,
    Stage6TransitionCostModel,
)

A = InstrumentId("BTCUSDT")
B = InstrumentId("ETHUSDT")
USDT = Currency("USDT")
NOW = TimestampNs(1_000)
HASH = "a" * 64


@dataclass(frozen=True, slots=True)
class ZeroPriceAdjustment:
    model_id: str
    model_version: str = "1.0.0"

    def adjust(
        self, quantity: object, reference_price: Price, side: OrderSide
    ) -> PriceAdjustmentResult:
        del quantity, side
        return PriceAdjustmentResult(
            CostStatus.ZERO,
            reference_price.amount,
            reference_price.amount,
            Decimal(0),
            Decimal(0),
            self.model_id,
            self.model_version,
        )


def engine(*, unavailable_spread: bool = False) -> ExecutionCostEngine:
    return ExecutionCostEngine(
        commission_model=BpsCommissionModel(Decimal("10")),
        slippage_model=FixedAdverseSlippageModel(Decimal("5")),
        spread_model=(
            UnavailableSpreadModel()
            if unavailable_spread
            else ZeroPriceAdjustment("ZERO_SPREAD")
        ),
        market_impact_model=ZeroPriceAdjustment("ZERO_IMPACT"),
        model_id="TEST_STAGE6_COSTS",
        model_version="1.0.0",
        scenario_id="BASELINE",
        scenario_configuration_hash=HASH,
    )


def reference(
    instrument_id: InstrumentId,
    *,
    timestamp: TimestampNs = NOW,
    available_at: TimestampNs = TimestampNs(NOW.value + 1),
) -> InstrumentReferencePrice:
    return InstrumentReferencePrice(
        instrument_id,
        Price(Decimal("100")),
        USDT,
        timestamp,
        available_at,
        "dataset-revision-1",
    )


def test_candidate_cost_model_uses_stage_six_terms_per_instrument() -> None:
    model = Stage6TransitionCostModel(engine(), (reference(A), reference(B)))
    estimate = model.estimate(
        (AllocationWeight(A, Decimal("0.4")), AllocationWeight(B, Decimal("0.2"))),
        (AllocationWeight(A, Decimal("0.5")),),
        Money(Decimal("10000"), USDT),
        decision_timestamp=TimestampNs(NOW.value + 2),
    )
    assert estimate.amount.amount == Decimal("4.5005")
    assert tuple(item.instrument_id for item in estimate.instrument_costs) == (A, B)
    assert estimate.instrument_costs[0].amount.amount == Decimal("1.4995")
    assert estimate.instrument_costs[1].amount.amount == Decimal("3.001")
    assert estimate.model_id == "TEST_STAGE6_COSTS"


def test_zero_transition_has_exact_zero_cost_without_fabricated_orders() -> None:
    model = Stage6TransitionCostModel(engine(), ())
    estimate = model.estimate(
        (AllocationWeight(A, Decimal("0.5")),),
        (AllocationWeight(A, Decimal("0.5")),),
        Money(Decimal("10000"), USDT),
        decision_timestamp=NOW,
    )
    assert estimate.amount.amount == 0
    assert estimate.instrument_costs == (
        InstrumentTransitionCost(A, Money(Decimal(0), USDT)),
    )


def test_missing_or_future_reference_price_fails_closed() -> None:
    model = Stage6TransitionCostModel(engine(), ())
    with pytest.raises(ValueError, match="reference price is missing"):
        model.estimate(
            (AllocationWeight(A, Decimal("0.5")),),
            (),
            Money(Decimal("10000"), USDT),
            decision_timestamp=TimestampNs(NOW.value + 2),
        )
    future = Stage6TransitionCostModel(
        engine(),
        (
            reference(
                A,
                timestamp=TimestampNs(NOW.value + 3),
                available_at=TimestampNs(NOW.value + 4),
            ),
        ),
    )
    with pytest.raises(ValueError, match="unavailable at decision time"):
        future.estimate(
            (AllocationWeight(A, Decimal("0.5")),),
            (),
            Money(Decimal("10000"), USDT),
            decision_timestamp=NOW,
        )


def test_unavailable_stage_six_cost_components_are_not_zeroed() -> None:
    model = Stage6TransitionCostModel(engine(unavailable_spread=True), (reference(A),))
    with pytest.raises(ValueError, match="unavailable or unmodeled"):
        model.estimate(
            (AllocationWeight(A, Decimal("0.5")),),
            (),
            Money(Decimal("10000"), USDT),
            decision_timestamp=TimestampNs(NOW.value + 2),
        )


def test_reference_price_currency_and_identity_are_validated() -> None:
    wrong_currency = InstrumentReferencePrice(
        A,
        Price(Decimal("100")),
        Currency("USD"),
        NOW,
        TimestampNs(NOW.value + 1),
        "dataset-revision-1",
    )
    model = Stage6TransitionCostModel(engine(), (wrong_currency,))
    with pytest.raises(ValueError, match="currency differs"):
        model.estimate(
            (AllocationWeight(A, Decimal("0.5")),),
            (),
            Money(Decimal("10000"), USDT),
            decision_timestamp=TimestampNs(NOW.value + 2),
        )
    with pytest.raises(ValueError, match="unique instruments"):
        Stage6TransitionCostModel(engine(), (reference(A), reference(A)))
