"""Tests for the Stage 6.3 execution-cost adapter."""

from decimal import Decimal

import pytest

from momentum_research_lab.domain.identifiers import InstrumentId
from momentum_research_lab.domain.primitives import Currency, Price
from momentum_research_lab.execution.costs.base import CostComponent, CostStatus
from momentum_research_lab.execution.costs.cost_models import ExecutionCostTerms
from momentum_research_lab.optimization.costs import transition_cost_estimate_from_stage6_terms

USDT = Currency("USDT")
A = InstrumentId("BTCUSDT")
B = InstrumentId("ETHUSDT")


def terms(commission_amount: str, *, unavailable_spread: bool = False) -> ExecutionCostTerms:
    spread = (
        CostComponent(CostStatus.UNAVAILABLE, None, USDT, None, "SPREAD", "1.0")
        if unavailable_spread
        else CostComponent(CostStatus.ZERO, Decimal(0), USDT, Decimal(0), "SPREAD", "1.0")
    )
    return ExecutionCostTerms(
        Price(Decimal("100")),
        Price(Decimal("100.05")),
        spread,
        CostComponent(
            CostStatus.ESTIMATED,
            Decimal("1"),
            USDT,
            Decimal("5"),
            "SLIPPAGE",
            "1.0",
        ),
        CostComponent(CostStatus.ZERO, Decimal(0), USDT, Decimal(0), "IMPACT", "1.0"),
        CostComponent(
            CostStatus.ESTIMATED,
            Decimal(commission_amount),
            USDT,
            Decimal("10"),
            "COMMISSION",
            "1.0",
        ),
        Decimal("5"),
        "STAGE6_COSTS",
        "1.0.0",
        "BASELINE",
        "a" * 64,
    )


def test_stage_six_cost_terms_aggregate_by_instrument_and_reconcile() -> None:
    estimate = transition_cost_estimate_from_stage6_terms(
        ((B, terms("1.5")), (A, terms("0.5")))
    )
    assert estimate.amount.amount == Decimal("4")
    assert tuple(item.instrument_id for item in estimate.instrument_costs) == (A, B)
    assert estimate.instrument_costs[0].amount.amount == Decimal("1.5")
    assert estimate.instrument_costs[1].amount.amount == Decimal("2.5")
    assert estimate.model_id == "STAGE6_COSTS"
    assert estimate.configuration_hash == "a" * 64


def test_stage_six_unavailable_cost_component_is_not_silently_zeroed() -> None:
    with pytest.raises(ValueError, match="unavailable or unmodeled"):
        transition_cost_estimate_from_stage6_terms(((A, terms("0.5", unavailable_spread=True)),))


def test_stage_six_cost_model_identity_must_be_consistent() -> None:
    other = terms("0.5")
    changed = ExecutionCostTerms(
        other.reference_price,
        other.fill_price,
        other.spread,
        other.slippage,
        other.market_impact,
        other.commission,
        other.total_adverse_rate_bps,
        "OTHER_MODEL",
        other.model_version,
        other.scenario_id,
        other.scenario_configuration_hash,
    )
    with pytest.raises(ValueError, match="identity must match"):
        transition_cost_estimate_from_stage6_terms(((A, terms("0.5")), (B, changed)))
