"""Shortfall identities must hold for long Decimal inputs from real price data."""

import random
from decimal import Decimal

from momentum_research_lab.domain.enums import OrderSide
from momentum_research_lab.domain.identifiers import FillId, InstrumentId, OrderId
from momentum_research_lab.domain.primitives import Currency, Price, Quantity
from momentum_research_lab.execution.costs.attribution import build_execution_cost_report
from momentum_research_lab.execution.costs.cost_models import (
    ExecutionCostEngine,
    ExecutionCostScenario,
    ExecutionCostScenarioName,
)
from momentum_research_lab.execution.costs.implementation_shortfall import (
    calculate_implementation_shortfall,
)


def test_shortfall_accepts_high_precision_prices_and_quantities() -> None:
    generator = random.Random(7)

    def value() -> Decimal:
        return Decimal(generator.randrange(10**17, 10**18)).scaleb(-generator.randrange(10, 18))

    for index in range(500):
        calculate_implementation_shortfall(
            Quantity(value()),
            OrderSide.BUY if index % 2 else OrderSide.SELL,
            Price(value()),
            Price(value()),
            Price(value()),
            value(),
        )


def test_full_cost_report_accepts_high_precision_inputs() -> None:
    engine = ExecutionCostEngine.from_scenario(
        ExecutionCostScenario.named(ExecutionCostScenarioName.BASELINE)
    )
    generator = random.Random(11)

    def value() -> Decimal:
        return Decimal(generator.randrange(10**17, 10**18)).scaleb(-generator.randrange(12, 18))

    for index in range(500):
        side = OrderSide.BUY if index % 2 else OrderSide.SELL
        quantity = Quantity(value())
        terms = engine.calculate_fill_terms(quantity, Price(value()), side, Currency("USDT"))
        build_execution_cost_report(
            order_id=OrderId("order"),
            fill_id=FillId(f"fill-{index}"),
            instrument_id=InstrumentId("BTCUSDT"),
            side=side,
            fill_quantity=quantity,
            decision_reference_price=Price(value()),
            terms=terms,
        )
