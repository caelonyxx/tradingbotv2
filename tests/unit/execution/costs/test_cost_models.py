"""Unit tests for decomposed transaction costs and attribution."""

from dataclasses import fields, replace
from decimal import Decimal

import pytest

from momentum_research_lab.domain.enums import OrderSide
from momentum_research_lab.domain.identifiers import FillId, InstrumentId, OrderId
from momentum_research_lab.domain.primitives import Currency, Price, Quantity
from momentum_research_lab.domain.serialization import canonical_json_text
from momentum_research_lab.execution.config import ExecutionConfig
from momentum_research_lab.execution.costs import (
    BpsCommissionModel,
    CostComponent,
    CostRateAssumption,
    CostStatus,
    ExecutionCostEngine,
    ExecutionCostReport,
    ExecutionCostScenario,
    ExecutionCostScenarioName,
    FixedAdverseSlippageModel,
    NoMarketImpactAssumption,
    OpportunityCostEstimate,
    PriceAdjustmentResult,
    UnavailableSpreadModel,
    build_execution_cost_report,
    calculate_implementation_shortfall,
    calculate_opportunity_cost,
    validate_execution_cost_report,
)

USDT = Currency("USDT")
BTC = InstrumentId("BTCUSDT")
QTY = Quantity(Decimal("2"))
REFERENCE = Price(Decimal("100"))


def unsafe_quantity(amount: Decimal) -> Quantity:
    value = object.__new__(Quantity)
    object.__setattr__(value, "amount", amount)
    return value


def test_commission_is_calculated_per_executed_fill() -> None:
    model = BpsCommissionModel(Decimal("10"))
    fee = model.calculate(QTY, REFERENCE, USDT)
    assert fee.status is CostStatus.ESTIMATED
    assert fee.amount == Decimal("0.2")
    assert fee.rate_bps == Decimal("10")
    assert fee.currency == USDT


def test_multiple_fill_commissions_sum_without_round_trip_double_charge() -> None:
    model = BpsCommissionModel(Decimal("10"))
    first = model.calculate(Quantity(Decimal("1")), Price(Decimal("100")), USDT)
    second = model.calculate(Quantity(Decimal("1")), Price(Decimal("200")), USDT)
    assert first.amount == Decimal("0.1")
    assert second.amount == Decimal("0.2")
    assert first.amount + second.amount == Decimal("0.3")


def test_zero_commission_is_explicitly_zero() -> None:
    component = BpsCommissionModel(Decimal(0)).calculate(QTY, REFERENCE, USDT)
    assert component.status is CostStatus.ZERO
    assert component.amount == 0
    assert component.rate_bps == 0


@pytest.mark.parametrize(
    "rate",
    [Decimal("-1"), Decimal("NaN"), Decimal("Infinity")],
)
def test_commission_rejects_invalid_rates(rate: Decimal) -> None:
    with pytest.raises(ValueError):
        BpsCommissionModel(rate)


def test_commission_rejects_non_decimal_rate_and_empty_identity() -> None:
    with pytest.raises(TypeError):
        BpsCommissionModel(10)  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        BpsCommissionModel(Decimal("1"), model_id=" ")


def test_commission_is_not_calculated_for_zero_quantity() -> None:
    with pytest.raises(ValueError, match="positive executed quantity"):
        BpsCommissionModel(Decimal("10")).calculate(
            unsafe_quantity(Decimal(0)), REFERENCE, USDT
        )


def test_fixed_slippage_is_adverse_for_buys_and_sells() -> None:
    model = FixedAdverseSlippageModel(Decimal("5"))
    buy = model.adjust(QTY, REFERENCE, OrderSide.BUY)
    sell = model.adjust(QTY, REFERENCE, OrderSide.SELL)
    assert buy.adjusted_price_amount == Decimal("100.05")
    assert sell.adjusted_price_amount == Decimal("99.95")
    assert buy.cost_amount == Decimal("0.10")
    assert sell.cost_amount == Decimal("0.10")
    assert buy.status is CostStatus.ESTIMATED
    assert sell.status is CostStatus.ESTIMATED


def test_zero_slippage_does_not_change_reference_price() -> None:
    result = FixedAdverseSlippageModel(Decimal(0)).adjust(
        QTY, REFERENCE, OrderSide.BUY
    )
    assert result.status is CostStatus.ZERO
    assert result.adjusted_price_amount == REFERENCE.amount
    assert result.cost_amount == 0
    assert result.rate_bps == 0


@pytest.mark.parametrize("rate", [Decimal("-1"), Decimal("10000"), Decimal("NaN")])
def test_slippage_rejects_invalid_rate(rate: Decimal) -> None:
    with pytest.raises(ValueError):
        FixedAdverseSlippageModel(rate)


def test_slippage_requires_positive_executed_quantity() -> None:
    with pytest.raises(ValueError, match="positive executed quantity"):
        FixedAdverseSlippageModel(Decimal("5")).adjust(
            unsafe_quantity(Decimal(0)), REFERENCE, OrderSide.BUY
        )


def test_spread_is_unavailable_without_bid_ask_observations() -> None:
    result = UnavailableSpreadModel().adjust(QTY, REFERENCE, OrderSide.BUY)
    assert result.status is CostStatus.UNAVAILABLE
    assert result.cost_amount is None
    assert result.rate_bps is None
    assert result.adjusted_price_amount == REFERENCE.amount


def test_market_impact_is_unmodeled_not_measured_zero() -> None:
    result = NoMarketImpactAssumption().adjust(QTY, REFERENCE, OrderSide.BUY)
    assert result.status is CostStatus.UNMODELED
    assert result.cost_amount is None
    assert result.rate_bps is None


def test_baseline_engine_composes_slippage_and_commission_once() -> None:
    engine = ExecutionCostEngine.from_execution_config(ExecutionConfig())
    terms = engine.calculate_fill_terms(QTY, REFERENCE, OrderSide.BUY, USDT)
    assert terms.fill_price.amount == Decimal("100.05")
    assert terms.total_adverse_rate_bps == Decimal("5")
    assert terms.slippage.status is CostStatus.ESTIMATED
    assert terms.slippage.amount == Decimal("0.10")
    assert terms.spread.status is CostStatus.UNAVAILABLE
    assert terms.spread.amount is None
    assert terms.market_impact.status is CostStatus.UNMODELED
    assert terms.market_impact.amount is None
    assert terms.commission.amount == Decimal("0.2001")
    assert terms.commission.status is CostStatus.ESTIMATED


def test_baseline_engine_adjusts_sell_price_downward() -> None:
    terms = ExecutionCostEngine.from_execution_config(ExecutionConfig()).calculate_fill_terms(
        QTY, REFERENCE, OrderSide.SELL, USDT
    )
    assert terms.fill_price.amount == Decimal("99.95")
    assert terms.slippage.amount == Decimal("0.10")
    assert terms.commission.amount == Decimal("0.1999")


def test_zero_cost_configuration_is_not_reported_as_unavailable() -> None:
    config = ExecutionConfig(commission_bps=Decimal(0), slippage_bps=Decimal(0))
    terms = ExecutionCostEngine.from_execution_config(config).calculate_fill_terms(
        QTY, REFERENCE, OrderSide.BUY, USDT
    )
    assert terms.fill_price == REFERENCE
    assert terms.slippage.status is CostStatus.ZERO
    assert terms.slippage.amount == 0
    assert terms.commission.status is CostStatus.ZERO
    assert terms.commission.amount == 0


def test_not_applicable_component_is_preserved_without_price_change() -> None:
    class NotApplicableSpread:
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

    engine = ExecutionCostEngine(
        BpsCommissionModel(Decimal("10")),
        FixedAdverseSlippageModel(Decimal("5")),
        NotApplicableSpread(),
        NoMarketImpactAssumption(),
    )
    terms = engine.calculate_fill_terms(QTY, REFERENCE, OrderSide.BUY, USDT)
    assert terms.spread.status is CostStatus.NOT_APPLICABLE
    assert terms.spread.amount == 0
    assert terms.fill_price.amount == Decimal("100.05")


def test_engine_rejects_inconsistent_model_reference_price() -> None:
    class WrongReferenceSlippage:
        model_id = "WRONG_REFERENCE"
        model_version = "1.0.0"

        def adjust(self, quantity, reference_price, side):
            del quantity, side
            return PriceAdjustmentResult(
                CostStatus.UNAVAILABLE,
                reference_price.amount + Decimal(1),
                reference_price.amount + Decimal(1),
                None,
                None,
                self.model_id,
                self.model_version,
            )

    engine = ExecutionCostEngine(
        BpsCommissionModel(Decimal("10")),
        WrongReferenceSlippage(),
        UnavailableSpreadModel(),
        NoMarketImpactAssumption(),
    )
    with pytest.raises(ValueError, match="reference price"):
        engine.calculate_fill_terms(QTY, REFERENCE, OrderSide.BUY, USDT)


def test_engine_rejects_nonpositive_fill_quantity() -> None:
    engine = ExecutionCostEngine.from_execution_config(ExecutionConfig())
    with pytest.raises(ValueError, match="positive executed quantity"):
        engine.calculate_fill_terms(
            unsafe_quantity(Decimal(0)), REFERENCE, OrderSide.BUY, USDT
        )


@pytest.mark.parametrize(
    ("name", "commission", "slippage"),
    [
        (ExecutionCostScenarioName.LOW_COST, Decimal("5"), Decimal("2")),
        (ExecutionCostScenarioName.BASELINE, Decimal("10"), Decimal("5")),
        (ExecutionCostScenarioName.HIGH_COST, Decimal("20"), Decimal("10")),
        (ExecutionCostScenarioName.STRESS, Decimal("30"), Decimal("20")),
    ],
)
def test_named_cost_scenarios_preserve_exact_per_side_parameters(
    name: ExecutionCostScenarioName, commission: Decimal, slippage: Decimal
) -> None:
    scenario = ExecutionCostScenario.named(name)
    assert scenario.commission_bps == commission
    assert scenario.slippage_bps == slippage
    assert dict(scenario.manifest_parameters) == {
        "execution_cost_scenario": name.value,
        "commission_bps_per_side": str(commission),
        "slippage_bps_per_side": str(slippage),
    }
    assert len(scenario.configuration_hash) == 64


def test_custom_scenario_requires_explicit_rates() -> None:
    with pytest.raises(ValueError, match="explicit"):
        ExecutionCostScenario.named(ExecutionCostScenarioName.CUSTOM)
    custom = ExecutionCostScenario(
        ExecutionCostScenarioName.CUSTOM, Decimal("7"), Decimal("3")
    )
    engine = ExecutionCostEngine.from_scenario(custom)
    assert engine.scenario_id == "CUSTOM"
    assert engine.scenario_configuration_hash == custom.configuration_hash


def test_named_scenarios_produce_reproducible_cost_terms() -> None:
    scenario = ExecutionCostScenario.named(ExecutionCostScenarioName.STRESS)
    first = ExecutionCostEngine.from_scenario(scenario).calculate_fill_terms(
        QTY, REFERENCE, OrderSide.BUY, USDT
    )
    second = ExecutionCostEngine.from_scenario(scenario).calculate_fill_terms(
        QTY, REFERENCE, OrderSide.BUY, USDT
    )
    assert first == second
    assert first.fill_price.amount == Decimal("100.2")
    assert first.scenario_configuration_hash == scenario.configuration_hash


def test_implementation_shortfall_decomposes_buy_market_move_and_friction() -> None:
    result = calculate_implementation_shortfall(
        QTY,
        OrderSide.BUY,
        Price(Decimal("100")),
        Price(Decimal("102")),
        Price(Decimal("102.05")),
        Decimal("0.2041"),
    )
    assert result.price_shortfall == Decimal("4.10")
    assert result.market_movement_cost == Decimal("4")
    assert result.execution_friction_cost == Decimal("0.10")
    assert result.total_shortfall == Decimal("4.3041")


def test_implementation_shortfall_uses_correct_sell_sign() -> None:
    result = calculate_implementation_shortfall(
        QTY,
        OrderSide.SELL,
        Price(Decimal("100")),
        Price(Decimal("98")),
        Price(Decimal("97.95")),
        Decimal("0.1959"),
    )
    assert result.price_shortfall == Decimal("4.10")
    assert result.market_movement_cost == Decimal("4")
    assert result.execution_friction_cost == Decimal("0.10")
    assert result.total_shortfall == Decimal("4.2959")


def test_implementation_shortfall_rejects_invalid_quantity_and_commission() -> None:
    with pytest.raises(ValueError, match="positive filled quantity"):
        calculate_implementation_shortfall(
            unsafe_quantity(Decimal(0)),
            OrderSide.BUY,
            REFERENCE,
            REFERENCE,
            REFERENCE,
            Decimal(0),
        )
    with pytest.raises(ValueError, match="commission"):
        calculate_implementation_shortfall(
            QTY, OrderSide.BUY, REFERENCE, REFERENCE, REFERENCE, Decimal("-1")
        )


def test_opportunity_cost_handles_buy_sell_zero_and_unavailable() -> None:
    buy = calculate_opportunity_cost(
        QTY, OrderSide.BUY, Price(Decimal("100")), Price(Decimal("105"))
    )
    sell = calculate_opportunity_cost(
        QTY, OrderSide.SELL, Price(Decimal("100")), Price(Decimal("95"))
    )
    zero = calculate_opportunity_cost(
        unsafe_quantity(Decimal(0)), OrderSide.BUY, REFERENCE, None
    )
    unavailable = calculate_opportunity_cost(QTY, OrderSide.BUY, REFERENCE, None)
    assert buy == OpportunityCostEstimate(CostStatus.ESTIMATED, Decimal("10"))
    assert sell == OpportunityCostEstimate(CostStatus.ESTIMATED, Decimal("10"))
    assert zero == OpportunityCostEstimate(CostStatus.ZERO, Decimal(0))
    assert unavailable == OpportunityCostEstimate(CostStatus.UNAVAILABLE, None)


def test_opportunity_cost_can_represent_a_favorable_signed_move() -> None:
    result = calculate_opportunity_cost(
        QTY, OrderSide.BUY, Price(Decimal("100")), Price(Decimal("95"))
    )
    assert result.status is CostStatus.ESTIMATED
    assert result.amount == Decimal("-10")


def test_opportunity_cost_rejects_negative_unfilled_quantity() -> None:
    with pytest.raises(ValueError, match="nonnegative"):
        calculate_opportunity_cost(
            unsafe_quantity(Decimal("-1")), OrderSide.BUY, REFERENCE, REFERENCE
        )


def make_report() -> ExecutionCostReport:
    terms = ExecutionCostEngine.from_execution_config(ExecutionConfig()).calculate_fill_terms(
        QTY, Price(Decimal("102")), OrderSide.BUY, USDT
    )
    return build_execution_cost_report(
        order_id=OrderId("order-1"),
        fill_id=FillId("fill-1"),
        instrument_id=BTC,
        side=OrderSide.BUY,
        fill_quantity=QTY,
        decision_reference_price=Price(Decimal("100")),
        terms=terms,
    )


def test_execution_cost_report_reconciles_shortfall_and_fee_once() -> None:
    report = make_report()
    assert report.market_movement_cost == Decimal("4")
    assert report.execution_friction_cost == Decimal("0.102")
    assert report.implementation_shortfall == Decimal("4.102")
    assert report.commission_amount == Decimal("0.204102")
    assert report.total_attributed_cost == Decimal("4.306102")
    assert report.spread_status is CostStatus.UNAVAILABLE
    assert report.spread_cost is None
    assert report.impact_status is CostStatus.UNMODELED
    assert report.impact_cost is None
    assert report.funding_status is CostStatus.NOT_APPLICABLE
    assert report.borrow_status is CostStatus.NOT_APPLICABLE


def test_execution_cost_report_includes_optional_opportunity_estimate() -> None:
    opportunity = calculate_opportunity_cost(
        Quantity(Decimal("1")), OrderSide.BUY, Price(Decimal("100")), Price(Decimal("105"))
    )
    terms = ExecutionCostEngine.from_execution_config(ExecutionConfig()).calculate_fill_terms(
        QTY, Price(Decimal("102")), OrderSide.BUY, USDT
    )
    report = build_execution_cost_report(
        order_id=OrderId("order-2"),
        fill_id=FillId("fill-2"),
        instrument_id=BTC,
        side=OrderSide.BUY,
        fill_quantity=QTY,
        decision_reference_price=Price(Decimal("100")),
        terms=terms,
        opportunity_cost=opportunity,
    )
    assert report.opportunity_cost_status is CostStatus.ESTIMATED
    assert report.opportunity_cost == Decimal("5")


@pytest.mark.parametrize(
    ("mutation", "message"),
    [
        ({"total_attributed_cost": Decimal("999")}, "exactly once"),
        ({"implementation_shortfall": Decimal("999")}, "does not reconcile"),
        ({"commission_status": CostStatus.UNAVAILABLE}, "commission must be modeled"),
        ({"spread_status": CostStatus.UNAVAILABLE, "spread_cost": Decimal(0)}, "unavailable"),
        ({"slippage_status": CostStatus.ESTIMATED, "slippage_rate_bps": None}, "positive rate"),
        ({"funding_status": CostStatus.ESTIMATED}, "funding is not applicable"),
        ({"borrow_cost": Decimal("1")}, "borrow is not applicable"),
        ({"opportunity_cost_status": CostStatus.ESTIMATED, "opportunity_cost": None}, "opportunity cost must be finite"),
    ],
)
def test_cost_report_validator_rejects_inconsistent_status_or_arithmetic(
    mutation: dict[str, object], message: str
) -> None:
    from momentum_research_lab.execution.costs.validation import validate_execution_cost_report

    report = replace(make_report(), **mutation)
    with pytest.raises(ValueError, match=message):
        validate_execution_cost_report(report)


def test_cost_report_validator_accepts_signed_opportunity_benefit() -> None:
    opportunity = OpportunityCostEstimate(CostStatus.ESTIMATED, Decimal("-5"))
    report = replace(
        make_report(),
        opportunity_cost_status=opportunity.status,
        opportunity_cost=opportunity.amount,
    )
    validate_execution_cost_report(report)


def test_cost_component_statuses_are_not_collapsed_to_zero() -> None:
    unavailable = CostComponent(
        CostStatus.UNAVAILABLE, None, USDT, None, "SPREAD", "1.0.0"
    )
    unmodeled = CostComponent(
        CostStatus.UNMODELED, None, USDT, None, "IMPACT", "1.0.0"
    )
    not_applicable = CostComponent(
        CostStatus.NOT_APPLICABLE, Decimal(0), USDT, None, "FUNDING", "1.0.0"
    )
    assert unavailable.amount is None
    assert unmodeled.amount is None
    assert not_applicable.amount == 0


def test_cost_rate_assumption_rejects_status_rate_conflict() -> None:
    with pytest.raises(ValueError, match="ZERO cost status"):
        CostRateAssumption(CostStatus.ZERO, Decimal("1"), "MODEL", "1.0.0")
    with pytest.raises(ValueError, match="None"):
        CostRateAssumption(CostStatus.UNAVAILABLE, Decimal(0), "MODEL", "1.0.0")


def test_price_adjustment_rejects_fabricated_unavailable_cost() -> None:
    with pytest.raises(ValueError, match="cannot fabricate"):
        PriceAdjustmentResult(
            CostStatus.UNAVAILABLE,
            REFERENCE.amount,
            REFERENCE.amount,
            Decimal("1"),
            None,
            "MODEL",
            "1.0.0",
        )


class FixedBpsAdjustment:
    def __init__(self, rate_bps: Decimal, model_id: str) -> None:
        self.rate_bps = rate_bps
        self.model_id = model_id
        self.model_version = "1.0.0"

    def adjust(self, quantity, reference_price, side):
        sign = Decimal(1) if side is OrderSide.BUY else Decimal(-1)
        adjusted = reference_price.amount * (
            Decimal(1) + sign * self.rate_bps / Decimal("10000")
        )
        cost = quantity.amount * reference_price.amount * self.rate_bps / Decimal("10000")
        return PriceAdjustmentResult(
            CostStatus.ESTIMATED,
            reference_price.amount,
            adjusted,
            cost,
            self.rate_bps,
            self.model_id,
            self.model_version,
        )


def test_estimated_spread_and_impact_are_composed_into_fill_price() -> None:
    engine = ExecutionCostEngine(
        BpsCommissionModel(Decimal("10")),
        FixedAdverseSlippageModel(Decimal("5")),
        FixedBpsAdjustment(Decimal("2"), "OBSERVED_SPREAD"),
        FixedBpsAdjustment(Decimal("3"), "ESTIMATED_IMPACT"),
    )
    terms = engine.calculate_fill_terms(QTY, REFERENCE, OrderSide.BUY, USDT)
    assert terms.total_adverse_rate_bps == Decimal("10")
    assert terms.fill_price.amount == Decimal("100.10")
    assert terms.spread.amount == Decimal("0.04")
    assert terms.slippage.amount == Decimal("0.10")
    assert terms.market_impact.amount == Decimal("0.06")
    assert terms.commission.amount == Decimal("0.2002")


def test_cost_report_does_not_add_price_components_twice() -> None:
    engine = ExecutionCostEngine(
        BpsCommissionModel(Decimal("10")),
        FixedAdverseSlippageModel(Decimal("5")),
        FixedBpsAdjustment(Decimal("2"), "OBSERVED_SPREAD"),
        FixedBpsAdjustment(Decimal("3"), "ESTIMATED_IMPACT"),
    )
    terms = engine.calculate_fill_terms(QTY, REFERENCE, OrderSide.BUY, USDT)
    report = build_execution_cost_report(
        order_id=OrderId("order-components"),
        fill_id=FillId("fill-components"),
        instrument_id=BTC,
        side=OrderSide.BUY,
        fill_quantity=QTY,
        decision_reference_price=REFERENCE,
        terms=terms,
    )
    assert report.implementation_shortfall == Decimal("0.20")
    assert report.total_attributed_cost == Decimal("0.4002")
    assert report.total_attributed_cost != (
        report.implementation_shortfall
        + report.commission_amount
        + report.spread_cost
        + report.slippage_cost
        + report.impact_cost
    )


def test_custom_model_hash_changes_when_any_rate_changes() -> None:
    first = ExecutionCostEngine(
        BpsCommissionModel(Decimal("10")),
        FixedAdverseSlippageModel(Decimal("5")),
        FixedBpsAdjustment(Decimal("2"), "SPREAD"),
        FixedBpsAdjustment(Decimal("3"), "IMPACT"),
    )
    second = ExecutionCostEngine(
        BpsCommissionModel(Decimal("10")),
        FixedAdverseSlippageModel(Decimal("5")),
        FixedBpsAdjustment(Decimal("4"), "SPREAD"),
        FixedBpsAdjustment(Decimal("3"), "IMPACT"),
    )
    assert first.scenario_configuration_hash != second.scenario_configuration_hash


def test_engine_rejects_adjustment_cost_that_does_not_reconcile() -> None:
    class IncorrectCostModel:
        model_id = "INCORRECT_COST"
        model_version = "1.0.0"

        def adjust(self, quantity, reference_price, side):
            del side
            return PriceAdjustmentResult(
                CostStatus.ESTIMATED,
                reference_price.amount,
                reference_price.amount + Decimal("0.05"),
                Decimal("999"),
                Decimal("5"),
                self.model_id,
                self.model_version,
            )

    engine = ExecutionCostEngine(
        BpsCommissionModel(Decimal("10")),
        IncorrectCostModel(),
        UnavailableSpreadModel(),
        NoMarketImpactAssumption(),
    )
    with pytest.raises(ValueError, match="does not reconcile"):
        engine.calculate_fill_terms(QTY, REFERENCE, OrderSide.BUY, USDT)


def test_scenario_rejects_invalid_cost_rates() -> None:
    with pytest.raises(ValueError):
        ExecutionCostScenario(ExecutionCostScenarioName.CUSTOM, Decimal("-1"), Decimal("1"))
    with pytest.raises(ValueError):
        ExecutionCostScenario(ExecutionCostScenarioName.CUSTOM, Decimal("1"), Decimal("10000"))


def test_engine_rejects_empty_composite_identity() -> None:
    with pytest.raises(ValueError, match="identity"):
        ExecutionCostEngine(
            BpsCommissionModel(Decimal("10")),
            FixedAdverseSlippageModel(Decimal("5")),
            UnavailableSpreadModel(),
            NoMarketImpactAssumption(),
            model_id=" ",
        )


def test_component_and_rate_contracts_reject_invalid_estimates() -> None:
    with pytest.raises(ValueError, match="estimated cost component"):
        CostComponent(CostStatus.ESTIMATED, Decimal("-1"), USDT, Decimal("5"), "M", "1")
    with pytest.raises(ValueError, match="modeled cost rate"):
        CostRateAssumption(CostStatus.ESTIMATED, Decimal("-1"), "M", "1")
    with pytest.raises(ValueError, match="positive prices"):
        PriceAdjustmentResult(
            CostStatus.UNAVAILABLE,
            Decimal(0),
            Decimal(0),
            None,
            None,
            "M",
            "1",
        )


def test_execution_cost_terms_reject_negative_total_rate() -> None:
    terms = ExecutionCostEngine.from_execution_config(ExecutionConfig()).calculate_fill_terms(
        QTY, REFERENCE, OrderSide.BUY, USDT
    )
    with pytest.raises(ValueError, match="total adverse cost rate"):
        replace(terms, total_adverse_rate_bps=Decimal("-1"))


def test_execution_cost_report_rejects_empty_model_identity() -> None:
    with pytest.raises(ValueError, match="model identity"):
        replace(make_report(), cost_model_id=" ")



def test_execution_cost_report_uses_canonical_domain_serialization() -> None:
    import json

    payload = json.loads(canonical_json_text(make_report()))
    assert payload["cost_model_id"] == "DECOMPOSED_EXECUTION_COSTS"
    assert payload["scenario_id"] == "CUSTOM"
    assert payload["commission_amount"] == "0.204102"
    assert payload["spread_status"] == "UNAVAILABLE"


@pytest.mark.parametrize(
    ("status", "rate"),
    [
        (CostStatus.ESTIMATED, Decimal(0)),
        (CostStatus.UNAVAILABLE, Decimal(0)),
        (CostStatus.UNMODELED, Decimal(0)),
        (CostStatus.NOT_APPLICABLE, Decimal(0)),
    ],
)
def test_cost_rate_assumption_rejects_status_rate_conflict(
    status: CostStatus, rate: Decimal
) -> None:
    with pytest.raises(ValueError):
        CostRateAssumption(status, rate, "MODEL", "1.0.0")


@pytest.mark.parametrize(
    ("model_id", "version"),
    [("", "1.0.0"), ("MODEL", "")],
)
def test_cost_rate_assumption_requires_model_identity(model_id: str, version: str) -> None:
    with pytest.raises(ValueError, match="identity"):
        CostRateAssumption(CostStatus.ZERO, Decimal(0), model_id, version)


@pytest.mark.parametrize(
    ("status", "amount", "rate"),
    [
        (CostStatus.ZERO, Decimal(1), Decimal(0)),
        (CostStatus.ZERO, Decimal(0), Decimal(1)),
        (CostStatus.NOT_APPLICABLE, Decimal(0), Decimal(1)),
        (CostStatus.UNAVAILABLE, Decimal(0), None),
        (CostStatus.UNMODELED, None, Decimal(1)),
        (CostStatus.ESTIMATED, None, Decimal(1)),
        (CostStatus.ESTIMATED, Decimal(1), Decimal(0)),
    ],
)
def test_cost_component_rejects_status_amount_rate_conflicts(
    status: CostStatus, amount: Decimal | None, rate: Decimal | None
) -> None:
    with pytest.raises(ValueError):
        CostComponent(status, amount, USDT, rate, "M", "1")


def test_cost_component_requires_model_identity() -> None:
    with pytest.raises(ValueError, match="identity"):
        CostComponent(CostStatus.ZERO, Decimal(0), USDT, Decimal(0), "", "1")


@pytest.mark.parametrize(
    ("status", "adjustment", "cost", "rate"),
    [
        (CostStatus.UNAVAILABLE, Decimal("1"), None, None),
        (CostStatus.NOT_APPLICABLE, Decimal(0), Decimal(1), None),
        (CostStatus.NOT_APPLICABLE, Decimal("1"), Decimal(0), None),
        (CostStatus.ZERO, Decimal(0), Decimal(1), Decimal(0)),
        (CostStatus.ZERO, Decimal("1"), Decimal(0), Decimal(0)),
        (CostStatus.ESTIMATED, Decimal(0), None, Decimal(1)),
        (CostStatus.ESTIMATED, Decimal(0), Decimal(0), None),
    ],
)
def test_price_adjustment_rejects_status_and_amount_conflicts(
    status: CostStatus, adjustment: Decimal, cost: Decimal | None, rate: Decimal | None
) -> None:
    with pytest.raises(ValueError):
        PriceAdjustmentResult(
            status,
            REFERENCE.amount,
            REFERENCE.amount + adjustment,
            cost,
            rate,
            "M",
            "1",
        )


def test_price_adjustment_requires_model_identity() -> None:
    with pytest.raises(ValueError, match="identity"):
        PriceAdjustmentResult(
            CostStatus.ZERO, REFERENCE.amount, REFERENCE.amount, Decimal(0), Decimal(0), "", "1"
        )


def test_opportunity_cost_estimate_rejects_status_amount_conflicts() -> None:
    with pytest.raises(ValueError):
        OpportunityCostEstimate(CostStatus.ZERO, Decimal(1))
    with pytest.raises(ValueError):
        OpportunityCostEstimate(CostStatus.UNAVAILABLE, Decimal(1))
    with pytest.raises(ValueError):
        OpportunityCostEstimate(CostStatus.ESTIMATED, None)


def test_execution_cost_report_rejects_invalid_identity_quantity_and_hash() -> None:
    report = make_report()
    with pytest.raises(ValueError, match="positive fill quantity"):
        replace(report, fill_quantity=unsafe_quantity(Decimal(0)))
    with pytest.raises(ValueError, match="scenario identity"):
        replace(report, scenario_id=" ")
    with pytest.raises(ValueError, match="SHA-256"):
        replace(report, scenario_configuration_hash="bad")


def test_cost_report_builder_fails_closed_without_commission_amount() -> None:
    from momentum_research_lab.execution.costs import CostComponent

    terms = ExecutionCostEngine.from_execution_config(ExecutionConfig()).calculate_fill_terms(
        QTY, REFERENCE, OrderSide.BUY, USDT
    )
    unavailable_fee = CostComponent(
        CostStatus.UNAVAILABLE, None, USDT, None, "FEE_UNAVAILABLE", "1.0.0"
    )
    bad_terms = replace(terms, commission=unavailable_fee)
    with pytest.raises(ValueError, match="modeled commission"):
        build_execution_cost_report(
            order_id=OrderId("order-no-fee"),
            fill_id=FillId("fill-no-fee"),
            instrument_id=BTC,
            side=OrderSide.BUY,
            fill_quantity=QTY,
            decision_reference_price=REFERENCE,
            terms=bad_terms,
        )


def _raw_report_with(**changes: object) -> ExecutionCostReport:
    original = make_report()
    raw = object.__new__(ExecutionCostReport)
    for item in fields(original):
        object.__setattr__(raw, item.name, changes.get(item.name, getattr(original, item.name)))
    return raw


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        ({"fill_quantity": unsafe_quantity(Decimal(0))}, "positive fill quantity"),
        ({"commission_amount": Decimal("-1")}, "commission amount"),
        ({"commission_rate_bps": Decimal("-1")}, "commission rate"),
        (
            {"commission_status": CostStatus.ZERO, "commission_amount": Decimal("1")},
            "zero commission status",
        ),
        (
            {"commission_status": CostStatus.ESTIMATED, "commission_rate_bps": Decimal(0)},
            "positive rate",
        ),
        ({"spread_status": CostStatus.ZERO, "spread_cost": Decimal("1")}, "zero or not-applicable"),
        ({"impact_status": CostStatus.ESTIMATED, "impact_cost": None}, "estimated cost component"),
        (
            {"slippage_status": CostStatus.ZERO, "slippage_rate_bps": Decimal("1")},
            "zero slippage",
        ),
        (
            {"slippage_status": CostStatus.NOT_APPLICABLE, "slippage_rate_bps": Decimal("1")},
            "cannot claim a rate",
        ),
        ({"market_movement_cost": Decimal("NaN")}, "must be finite"),
        ({"execution_friction_cost": Decimal("999")}, "does not reconcile"),
        ({"opportunity_cost_status": CostStatus.ZERO, "opportunity_cost": Decimal("1")}, "must be zero"),
        (
            {"opportunity_cost_status": CostStatus.UNAVAILABLE, "opportunity_cost": Decimal("1")},
            "cannot have an amount",
        ),
    ],
)
def test_cost_report_validator_rejects_all_inconsistent_fields(
    changes: dict[str, object], message: str
) -> None:
    from momentum_research_lab.execution.costs.validation import validate_execution_cost_report

    with pytest.raises(ValueError, match=message):
        validate_execution_cost_report(_raw_report_with(**changes))


def test_cost_engine_rejects_invalid_scenario_hash_and_terms_currency() -> None:
    with pytest.raises(ValueError, match="SHA-256"):
        ExecutionCostEngine(
            BpsCommissionModel(Decimal("10")),
            FixedAdverseSlippageModel(Decimal("5")),
            UnavailableSpreadModel(),
            NoMarketImpactAssumption(),
            scenario_configuration_hash="invalid",
        )
    terms = ExecutionCostEngine.from_execution_config(ExecutionConfig()).calculate_fill_terms(
        QTY, REFERENCE, OrderSide.BUY, USDT
    )
    usd_spread = CostComponent(
        CostStatus.UNAVAILABLE, None, Currency("USD"), None, "SPREAD", "1.0.0"
    )
    with pytest.raises(ValueError, match="one quote currency"):
        replace(terms, spread=usd_spread)


def test_implementation_shortfall_record_rejects_invalid_state() -> None:
    valid = calculate_implementation_shortfall(
        QTY, OrderSide.BUY, REFERENCE, REFERENCE, Price(Decimal("100.05")), Decimal("0.2")
    )
    with pytest.raises(ValueError, match="positive filled quantity"):
        replace(valid, quantity=unsafe_quantity(Decimal(0)))
    with pytest.raises(ValueError, match="commission"):
        replace(valid, commission_amount=Decimal("-1"))
    with pytest.raises(ValueError, match="must be finite"):
        replace(valid, price_shortfall=Decimal("NaN"))
    with pytest.raises(ValueError, match="market movement plus execution friction"):
        replace(valid, price_shortfall=Decimal("999"))
    with pytest.raises(ValueError, match="commission exactly once"):
        replace(valid, total_shortfall=Decimal("999"))


def test_scenario_contract_rejects_wrong_types_and_unknown_names() -> None:
    with pytest.raises(TypeError, match="scenario name"):
        ExecutionCostScenario("BASELINE", Decimal("10"), Decimal("5"))  # type: ignore[arg-type]
    with pytest.raises(TypeError, match="must use Decimal"):
        ExecutionCostScenario(
            ExecutionCostScenarioName.CUSTOM, 10, Decimal("5")  # type: ignore[arg-type]
        )
    with pytest.raises(ValueError):
        ExecutionCostScenario.named("NOT_A_SCENARIO")


def test_execution_cost_terms_reject_identity_and_hash_conflicts() -> None:
    terms = ExecutionCostEngine.from_execution_config(ExecutionConfig()).calculate_fill_terms(
        QTY, REFERENCE, OrderSide.BUY, USDT
    )
    with pytest.raises(ValueError, match="identity"):
        replace(terms, model_id=" ")
    with pytest.raises(ValueError, match="SHA-256"):
        replace(terms, scenario_configuration_hash="bad")


def test_engine_rejects_inactive_component_that_changes_price() -> None:
    class InvalidUnavailableSpread:
        model_id = "INVALID_UNAVAILABLE_SPREAD"
        model_version = "1.0.0"

        def adjust(self, quantity, reference_price, side):
            del quantity, side
            return type(
                "Result",
                (),
                {
                    "status": CostStatus.UNAVAILABLE,
                    "reference_price_amount": reference_price.amount,
                    "adjusted_price_amount": reference_price.amount + Decimal("1"),
                    "cost_amount": None,
                    "rate_bps": None,
                    "model_id": self.model_id,
                    "model_version": self.model_version,
                },
            )()

    engine = ExecutionCostEngine(
        BpsCommissionModel(Decimal("10")),
        FixedAdverseSlippageModel(Decimal("5")),
        InvalidUnavailableSpread(),
        NoMarketImpactAssumption(),
    )
    with pytest.raises(ValueError, match="inactive cost component"):
        engine.calculate_fill_terms(QTY, REFERENCE, OrderSide.BUY, USDT)


def test_execution_cost_terms_reject_mismatched_component_rate_and_unmodeled_fee() -> None:
    terms = ExecutionCostEngine.from_execution_config(ExecutionConfig()).calculate_fill_terms(
        QTY, REFERENCE, OrderSide.BUY, USDT
    )
    with pytest.raises(ValueError, match="equal modeled component rates"):
        replace(terms, total_adverse_rate_bps=Decimal("6"))
    unavailable_fee = CostComponent(
        CostStatus.UNAVAILABLE, None, USDT, None, "FEE", "1.0.0"
    )
    with pytest.raises(ValueError, match="commission must be modeled"):
        replace(terms, commission=unavailable_fee)


def test_slippage_model_requires_nonempty_identity() -> None:
    with pytest.raises(ValueError, match="identity"):
        FixedAdverseSlippageModel(Decimal("5"), model_id=" ")


def test_cost_report_validator_rejects_unavailable_or_estimated_negative_components() -> None:
    from momentum_research_lab.execution.costs.validation import validate_execution_cost_report

    with pytest.raises(ValueError, match="unavailable or unmodeled"):
        validate_execution_cost_report(
            _raw_report_with(
                spread_status=CostStatus.UNMODELED,
                spread_cost=Decimal(0),
            )
        )
    with pytest.raises(ValueError, match="finite nonnegative"):
        validate_execution_cost_report(
            _raw_report_with(
                impact_status=CostStatus.ESTIMATED,
                impact_cost=Decimal("-1"),
            )
        )


def test_cost_report_validator_rejects_nonfinite_commission_and_opportunity_cost() -> None:
    from momentum_research_lab.execution.costs.validation import validate_execution_cost_report

    with pytest.raises(ValueError, match="commission amount"):
        validate_execution_cost_report(
            _raw_report_with(commission_amount=Decimal("NaN"))
        )
    with pytest.raises(ValueError, match="commission rate"):
        validate_execution_cost_report(
            _raw_report_with(commission_rate_bps=Decimal("Infinity"))
        )
    with pytest.raises(ValueError, match="opportunity cost must be finite"):
        validate_execution_cost_report(
            _raw_report_with(
                opportunity_cost_status=CostStatus.ESTIMATED,
                opportunity_cost=Decimal("NaN"),
            )
        )
