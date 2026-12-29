"""Decomposed transaction-cost and implementation-shortfall tests."""

from dataclasses import replace
from decimal import Decimal

import pytest

from momentum_research_lab.domain.enums import OrderSide
from momentum_research_lab.domain.identifiers import FillId, InstrumentId, OrderId
from momentum_research_lab.domain.primitives import Currency, Price, Quantity
from momentum_research_lab.execution.config import ExecutionConfig
from momentum_research_lab.execution.costs.base import (
    CostComponent,
    CostRateAssumption,
    CostStatus,
    PriceAdjustmentResult,
)
from momentum_research_lab.execution.costs.commission import BpsCommissionModel
from momentum_research_lab.execution.costs.cost_models import ExecutionCostEngine
from momentum_research_lab.execution.costs.implementation_shortfall import (
    calculate_implementation_shortfall,
)
from momentum_research_lab.execution.costs.market_impact import NoMarketImpactAssumption
from momentum_research_lab.execution.costs.opportunity_cost import calculate_opportunity_cost
from momentum_research_lab.execution.costs.reporting import build_execution_cost_report
from momentum_research_lab.execution.costs.scenarios import (
    BASELINE,
    COST_SCENARIOS,
    HIGH_COST,
    LOW_COST,
    STRESS,
    CostScenario,
)
from momentum_research_lab.execution.costs.slippage import FixedAdverseSlippageModel
from momentum_research_lab.execution.costs.spread import UnavailableSpreadModel
from momentum_research_lab.execution.costs.validation import (
    CostAttributionError,
    validate_cost_terms,
    validate_shortfall_decomposition,
)

USDT = Currency("USDT")


def test_commission_is_calculated_per_executed_fill_not_order() -> None:
    model = BpsCommissionModel(Decimal("10"))
    first = model.calculate(Quantity(Decimal("2")), Price(Decimal("100")), USDT)
    second = model.calculate(Quantity(Decimal("1")), Price(Decimal("50")), USDT)
    assert first.status is CostStatus.ESTIMATED
    assert first.amount == Decimal("0.2")
    assert second.amount == Decimal("0.05")
    assert first.currency == USDT


def test_zero_commission_is_explicit_zero_status() -> None:
    component = BpsCommissionModel(Decimal(0)).calculate(
        Quantity(Decimal("1")), Price(Decimal("10")), USDT
    )
    assert component.status is CostStatus.ZERO
    assert component.amount == 0


@pytest.mark.parametrize("rate", [Decimal("-1"), Decimal("NaN"), Decimal("Infinity")])
def test_commission_rejects_invalid_rates(rate: Decimal) -> None:
    with pytest.raises(ValueError, match="commission rate"):
        BpsCommissionModel(rate)


def test_fixed_slippage_is_adverse_for_buys_and_sells() -> None:
    model = FixedAdverseSlippageModel(Decimal("5"))
    quantity = Quantity(Decimal("2"))
    reference = Price(Decimal("100"))
    buy = model.adjust(quantity, reference, OrderSide.BUY)
    sell = model.adjust(quantity, reference, OrderSide.SELL)
    assert buy.adjusted_price_amount == Decimal("100.05")
    assert sell.adjusted_price_amount == Decimal("99.95")
    assert buy.cost_amount == Decimal("0.10")
    assert sell.cost_amount == Decimal("0.10")
    assert buy.status is CostStatus.ESTIMATED
    assert sell.status is CostStatus.ESTIMATED


def test_zero_slippage_is_explicit_zero_and_invalid_rates_fail() -> None:
    zero = FixedAdverseSlippageModel(Decimal(0)).adjust(
        Quantity(Decimal("1")), Price(Decimal("10")), OrderSide.BUY
    )
    assert zero.status is CostStatus.ZERO
    assert zero.cost_amount == 0
    with pytest.raises(ValueError, match="slippage rate"):
        FixedAdverseSlippageModel(Decimal("10000"))


def test_spread_and_market_impact_are_not_falsely_reported_as_zero() -> None:
    quantity = Quantity(Decimal("1"))
    reference = Price(Decimal("100"))
    spread = UnavailableSpreadModel().adjust(quantity, reference, OrderSide.BUY)
    impact = NoMarketImpactAssumption().adjust(quantity, reference, OrderSide.BUY)
    assert spread.status is CostStatus.UNAVAILABLE
    assert spread.cost_amount is None
    assert impact.status is CostStatus.UNMODELED
    assert impact.cost_amount is None
    assert spread.adjusted_price_amount == reference.amount
    assert impact.adjusted_price_amount == reference.amount


def test_baseline_cost_engine_separates_price_slippage_and_commission() -> None:
    engine = ExecutionCostEngine.from_execution_config(
        ExecutionConfig(commission_bps=Decimal("10"), slippage_bps=Decimal("5"))
    )
    terms = engine.calculate_fill_terms(
        Quantity(Decimal("2")), Price(Decimal("100")), OrderSide.BUY, USDT
    )
    assert terms.fill_price.amount == Decimal("100.05")
    assert terms.slippage.status is CostStatus.ESTIMATED
    assert terms.slippage.amount == Decimal("0.10")
    assert terms.spread.status is CostStatus.UNAVAILABLE
    assert terms.spread.amount is None
    assert terms.market_impact.status is CostStatus.UNMODELED
    assert terms.market_impact.amount is None
    assert terms.commission.amount == Decimal("0.2001")
    assert terms.total_adverse_rate_bps == Decimal("5")
    validate_cost_terms(terms, OrderSide.BUY, Quantity(Decimal("2")))


def test_sell_cost_engine_applies_adverse_price_direction_and_fee_once() -> None:
    engine = ExecutionCostEngine.from_execution_config(ExecutionConfig())
    terms = engine.calculate_fill_terms(
        Quantity(Decimal("2")), Price(Decimal("100")), OrderSide.SELL, USDT
    )
    assert terms.fill_price.amount == Decimal("99.95")
    assert terms.slippage.amount == Decimal("0.10")
    assert terms.commission.amount == Decimal("0.1999")
    assert terms.fill_price.amount != Decimal("99.95") - terms.commission.amount


def test_zero_cost_configuration_has_no_price_adjustment_or_fee() -> None:
    engine = ExecutionCostEngine.from_execution_config(
        ExecutionConfig(commission_bps=Decimal(0), slippage_bps=Decimal(0))
    )
    terms = engine.calculate_fill_terms(
        Quantity(Decimal("3")), Price(Decimal("12")), OrderSide.BUY, USDT
    )
    assert terms.fill_price == Price(Decimal("12"))
    assert terms.slippage.status is CostStatus.ZERO
    assert terms.commission.status is CostStatus.ZERO
    assert terms.commission.amount == 0


def test_cost_engine_rejects_zero_quantity_and_invalid_model_identity() -> None:
    engine = ExecutionCostEngine.from_execution_config(ExecutionConfig())
    with pytest.raises(ValueError, match="positive executed quantity"):
        engine.calculate_fill_terms(Quantity(Decimal(0)), Price(Decimal("10")), OrderSide.BUY, USDT)
    with pytest.raises(ValueError, match="composite cost model identity"):
        ExecutionCostEngine(
            BpsCommissionModel(Decimal("10")),
            FixedAdverseSlippageModel(Decimal("5")),
            UnavailableSpreadModel(),
            NoMarketImpactAssumption(),
            model_id="",
        )


def test_implementation_shortfall_separates_market_gap_from_execution_friction() -> None:
    result = calculate_implementation_shortfall(
        Quantity(Decimal("2")),
        OrderSide.BUY,
        Price(Decimal("100")),
        Price(Decimal("102")),
        Price(Decimal("102.05")),
        Decimal("0.2041"),
    )
    assert result.market_movement == Decimal("4")
    assert result.execution_friction == Decimal("0.10")
    assert result.price_shortfall == Decimal("4.10")
    assert result.total_with_commission == Decimal("4.3041")


def test_sell_implementation_shortfall_uses_opposite_side_sign() -> None:
    result = calculate_implementation_shortfall(
        Quantity(Decimal("2")),
        OrderSide.SELL,
        Price(Decimal("100")),
        Price(Decimal("98")),
        Price(Decimal("97.951")),
        Decimal("0.195902"),
    )
    assert result.market_movement == Decimal("4")
    assert result.execution_friction == Decimal("0.098")
    assert result.price_shortfall == Decimal("4.098")


def test_shortfall_rejects_invalid_quantity_and_commission() -> None:
    with pytest.raises(ValueError, match="positive fill quantity"):
        calculate_implementation_shortfall(
            Quantity(Decimal(0)), OrderSide.BUY, Price(Decimal("1")),
            Price(Decimal("1")), Price(Decimal("1")), Decimal(0),
        )
    with pytest.raises(ValueError, match="commission"):
        calculate_implementation_shortfall(
            Quantity(Decimal("1")), OrderSide.BUY, Price(Decimal("1")),
            Price(Decimal("1")), Price(Decimal("1")), Decimal("-1"),
        )


def test_cost_report_contains_decomposed_cost_statuses_and_shortfall() -> None:
    engine = ExecutionCostEngine.from_execution_config(ExecutionConfig())
    terms = engine.calculate_fill_terms(
        Quantity(Decimal("2")), Price(Decimal("102")), OrderSide.BUY, USDT
    )
    report = build_execution_cost_report(
        order_id=OrderId("order-cost-1"),
        fill_id=FillId("fill-cost-1"),
        instrument_id=InstrumentId("BTCUSDT"),
        side=OrderSide.BUY,
        fill_quantity=Quantity(Decimal("2")),
        decision_reference_price=Price(Decimal("100")),
        execution_reference_price=Price(Decimal("102")),
        terms=terms,
    )
    assert report.market_movement_cost == Decimal("4")
    assert report.execution_friction_cost == Decimal("0.102")
    assert report.implementation_shortfall == Decimal("4.102")
    assert (
        report.total_attributed_cost
        == report.implementation_shortfall + report.commission_amount
    )
    assert report.spread_status is CostStatus.UNAVAILABLE
    assert report.spread_cost is None
    assert report.impact_status is CostStatus.UNMODELED
    assert report.impact_cost is None
    assert report.funding_status is CostStatus.NOT_APPLICABLE
    assert report.borrow_status is CostStatus.NOT_APPLICABLE


def test_cost_report_rejects_double_counted_total() -> None:
    engine = ExecutionCostEngine.from_execution_config(ExecutionConfig())
    terms = engine.calculate_fill_terms(
        Quantity(Decimal("1")), Price(Decimal("10")), OrderSide.BUY, USDT
    )
    report = build_execution_cost_report(
        order_id=OrderId("order-cost-2"),
        fill_id=FillId("fill-cost-2"),
        instrument_id=InstrumentId("BTCUSDT"),
        side=OrderSide.BUY,
        fill_quantity=Quantity(Decimal("1")),
        decision_reference_price=Price(Decimal("10")),
        execution_reference_price=Price(Decimal("10")),
        terms=terms,
    )
    with pytest.raises(ValueError, match="total attributed cost"):
        replace(report, total_attributed_cost=report.total_attributed_cost + Decimal("1"))


def test_opportunity_cost_distinguishes_not_applicable_unavailable_and_estimated() -> None:
    none = calculate_opportunity_cost(
        Quantity(Decimal(0)), OrderSide.BUY, Price(Decimal("100")), None, USDT
    )
    unavailable = calculate_opportunity_cost(
        Quantity(Decimal("1")), OrderSide.BUY, Price(Decimal("100")), None, USDT
    )
    estimated = calculate_opportunity_cost(
        Quantity(Decimal("2")), OrderSide.BUY, Price(Decimal("100")), Price(Decimal("105")), USDT
    )
    assert none.status is CostStatus.NOT_APPLICABLE and none.amount == 0
    assert unavailable.status is CostStatus.UNAVAILABLE and unavailable.amount is None
    assert estimated.status is CostStatus.ESTIMATED and estimated.amount == Decimal("10")


def test_opportunity_cost_for_sell_and_negative_quantity() -> None:
    result = calculate_opportunity_cost(
        Quantity(Decimal("2")), OrderSide.SELL, Price(Decimal("100")), Price(Decimal("95")), USDT
    )
    assert result.amount == Decimal("10")
    with pytest.raises(ValueError, match="cannot be negative"):
        calculate_opportunity_cost(
            Quantity(Decimal("-1")),
            OrderSide.BUY,
            Price(Decimal("100")),
            Price(Decimal("101")),
            USDT
        )


def test_cost_sensitivity_scenarios_are_explicit_and_reproducible() -> None:
    assert tuple(item.scenario_id for item in COST_SCENARIOS) == (
        "LOW_COST", "BASELINE", "HIGH_COST", "STRESS"
    )
    assert (LOW_COST.commission_bps_per_side, LOW_COST.slippage_bps_per_side) == (
        Decimal("5"), Decimal("2")
    )
    assert (BASELINE.commission_bps_per_side, BASELINE.slippage_bps_per_side) == (
        Decimal("10"), Decimal("5")
    )
    assert (HIGH_COST.commission_bps_per_side, HIGH_COST.slippage_bps_per_side) == (
        Decimal("20"), Decimal("10")
    )
    assert (STRESS.commission_bps_per_side, STRESS.slippage_bps_per_side) == (
        Decimal("30"), Decimal("20")
    )
    assert BASELINE.to_execution_config() == ExecutionConfig()
    with pytest.raises(ValueError, match="scenario ID"):
        CostScenario("", Decimal("10"), Decimal("5"))
    with pytest.raises(ValueError, match="basis points"):
        CostScenario("BAD", Decimal("-1"), Decimal("5"))


def test_cost_status_value_objects_reject_inconsistent_values() -> None:
    with pytest.raises(ValueError, match="zero rate"):
        CostRateAssumption(CostStatus.ZERO, Decimal("1"), "model", "1")
    with pytest.raises(ValueError, match="None"):
        CostRateAssumption(CostStatus.UNAVAILABLE, Decimal("1"), "model", "1")
    with pytest.raises(ValueError, match="zero amount"):
        CostComponent(CostStatus.NOT_APPLICABLE, Decimal("1"), USDT, None, "model", "1")
    with pytest.raises(ValueError, match="None amount"):
        CostComponent(CostStatus.UNMODELED, Decimal(0), USDT, None, "model", "1")
    with pytest.raises(ValueError, match="not-applicable"):
        PriceAdjustmentResult(
            CostStatus.NOT_APPLICABLE, Decimal("10"), Decimal("11"), Decimal(0), None,
            "model", "1",
        )


def test_cost_term_validation_detects_mismatched_component_sum() -> None:
    engine = ExecutionCostEngine.from_execution_config(ExecutionConfig())
    terms = engine.calculate_fill_terms(
        Quantity(Decimal("1")), Price(Decimal("100")), OrderSide.BUY, USDT
    )
    corrupted = replace(terms, fill_price=Price(Decimal("100.2")))
    with pytest.raises(CostAttributionError, match="do not reconcile"):
        validate_cost_terms(corrupted, OrderSide.BUY, Quantity(Decimal("1")))
    validate_shortfall_decomposition(
        Quantity(Decimal("1")), OrderSide.BUY, Price(Decimal("100")),
        Price(Decimal("101")), Price(Decimal("101.05")), Decimal("0.10105"),
    )



class NotApplicableSpreadModel:
    model_id = "SPREAD_NOT_APPLICABLE"
    model_version = "1.0.0"

    def adjust(self, quantity, reference_price, side):
        del quantity, side
        return PriceAdjustmentResult(
            CostStatus.NOT_APPLICABLE,
            reference_price.amount,
            reference_price.amount,
            Decimal(0),
            None,
            self.model_id,
            self.model_version,
        )


class MismatchedReferenceSpreadModel:
    model_id = "MISMATCHED_SPREAD"
    model_version = "1.0.0"

    def adjust(self, quantity, reference_price, side):
        del side
        mismatched = reference_price.amount + Decimal("1")
        rate = Decimal("1")
        adjusted = mismatched * (
            Decimal(1) + rate / Decimal("10000")
        )
        cost = quantity.amount * mismatched * rate / Decimal("10000")
        return PriceAdjustmentResult(
            CostStatus.ESTIMATED,
            mismatched,
            adjusted,
            cost,
            rate,
            self.model_id,
            self.model_version,
        )


def test_not_applicable_spread_is_distinct_from_unavailable() -> None:
    engine = ExecutionCostEngine(
        BpsCommissionModel(Decimal("10")),
        FixedAdverseSlippageModel(Decimal("5")),
        NotApplicableSpreadModel(),
        NoMarketImpactAssumption(),
    )
    terms = engine.calculate_fill_terms(
        Quantity(Decimal("1")), Price(Decimal("100")), OrderSide.BUY, USDT
    )
    assert terms.spread.status is CostStatus.NOT_APPLICABLE
    assert terms.spread.amount == 0
    assert terms.slippage.status is CostStatus.ESTIMATED


def test_cost_engine_rejects_mismatched_component_reference_price() -> None:
    engine = ExecutionCostEngine(
        BpsCommissionModel(Decimal("10")),
        FixedAdverseSlippageModel(Decimal("5")),
        MismatchedReferenceSpreadModel(),
        NoMarketImpactAssumption(),
    )
    with pytest.raises(ValueError, match="mismatched reference price"):
        engine.calculate_fill_terms(
            Quantity(Decimal("1")), Price(Decimal("100")), OrderSide.BUY, USDT
        )


def test_cost_scenario_manifest_records_exact_assumptions() -> None:
    record = BASELINE.to_manifest_record()
    assert record == {
        "cost_scenario_id": "BASELINE",
        "commission_bps_per_side": "10",
        "slippage_bps_per_side": "5",
    }
    assert len(BASELINE.configuration_hash) == 64
    assert BASELINE.configuration_hash == BASELINE.configuration_hash
