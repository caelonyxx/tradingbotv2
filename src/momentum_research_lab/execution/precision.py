"""Decimal quantity precision and market-order constraint resolution."""

from dataclasses import dataclass
from decimal import ROUND_DOWN, Decimal, localcontext

from momentum_research_lab.domain.instruments import InstrumentConstraints, InstrumentMetadataRecord
from momentum_research_lab.domain.primitives import Price, Quantity
from momentum_research_lab.execution.errors import UnsupportedHistoricalConstraintsError


@dataclass(frozen=True, slots=True)
class MarketOrderConstraints:
    quantity_step: Decimal
    minimum_quantity: Decimal | None
    maximum_quantity: Decimal | None
    minimum_notional: Decimal | None
    maximum_notional: Decimal | None


def round_down_to_step(quantity: Decimal, step: Decimal) -> Decimal:
    if not quantity.is_finite() or quantity < 0:
        raise ValueError("quantity must be finite and nonnegative")
    if not step.is_finite() or step <= 0:
        raise ValueError("quantity step must be finite and positive")
    with localcontext() as ctx:
        ctx.prec = 34
        units = (quantity / step).to_integral_value(rounding=ROUND_DOWN)
        return units * step


def resolve_market_constraints(
    metadata: InstrumentMetadataRecord,
) -> MarketOrderConstraints:
    if not metadata.historical_evidence:
        raise UnsupportedHistoricalConstraintsError(
            "instrument metadata lacks historical validity evidence"
        )
    relevant_unknown = {
        value.upper()
        for value in metadata.unknown_source_filters
        if value.upper() in {"LOT_SIZE", "MARKET_LOT_SIZE", "MIN_NOTIONAL", "NOTIONAL"}
    }
    if relevant_unknown:
        raise UnsupportedHistoricalConstraintsError(
            f"unknown mandatory market filters: {','.join(sorted(relevant_unknown))}"
        )
    constraints: InstrumentConstraints = metadata.constraints
    step: Quantity | None = constraints.market_quantity_step or constraints.quantity_step
    if step is None:
        raise UnsupportedHistoricalConstraintsError(
            "historical market quantity step is unavailable"
        )
    minimum = constraints.market_minimum_quantity or constraints.minimum_quantity
    maximum = constraints.market_maximum_quantity or constraints.maximum_quantity
    if minimum is None or maximum is None or constraints.minimum_notional is None:
        raise UnsupportedHistoricalConstraintsError(
            "mandatory historical market minimum/maximum quantity and "
            "minimum notional are incomplete"
        )
    return MarketOrderConstraints(
        step.amount,
        None if minimum is None else minimum.amount,
        None if maximum is None else maximum.amount,
        constraints.minimum_notional,
        constraints.maximum_notional,
    )


def validate_market_order(
    quantity: Decimal, price: Price, constraints: MarketOrderConstraints
) -> str | None:
    if quantity <= 0:
        return "quantity must be positive"
    if constraints.minimum_quantity is not None and quantity < constraints.minimum_quantity:
        return "quantity is below historical market minimum quantity"
    if constraints.maximum_quantity is not None and quantity > constraints.maximum_quantity:
        return "quantity exceeds historical market maximum quantity"
    with localcontext() as ctx:
        ctx.prec = 34
        notional = quantity * price.amount
        if constraints.minimum_notional is not None and notional < constraints.minimum_notional:
            return "notional is below historical minimum notional"
        if constraints.maximum_notional is not None and notional > constraints.maximum_notional:
            return "notional exceeds historical maximum notional"
    return None
