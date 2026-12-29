"""Financial identities and no-double-count validation for cost attribution."""

from decimal import Decimal

from momentum_research_lab.domain.enums import OrderSide
from momentum_research_lab.domain.primitives import Price, Quantity
from momentum_research_lab.execution.costs.cost_models import ExecutionCostTerms
from momentum_research_lab.execution.costs.implementation_shortfall import (
    calculate_implementation_shortfall,
)


class CostAttributionError(ValueError):
    """Cost components do not reconcile or have been double-counted."""


def validate_cost_terms(terms: ExecutionCostTerms, side: OrderSide, quantity: Quantity) -> None:
    expected_sign = Decimal(1) if side is OrderSide.BUY else Decimal(-1)
    total_modeled = sum(
        (component.amount or Decimal(0))
        for component in (terms.spread, terms.slippage, terms.market_impact)
    )
    price_friction = quantity.amount * expected_sign * (
        terms.fill_price.amount - terms.reference_price.amount
    )
    if total_modeled != price_friction:
        raise CostAttributionError(
            "modeled price components do not reconcile to fill-price adjustment"
        )
    if terms.commission.amount is not None and terms.commission.amount < 0:
        raise CostAttributionError("commission cannot be negative")


def validate_shortfall_decomposition(
    quantity: Quantity,
    side: OrderSide,
    decision_price: Price,
    open_price: Price,
    fill_price: Price,
    commission: Decimal,
) -> None:
    calculate_implementation_shortfall(
        quantity, side, decision_price, open_price, fill_price, commission
    )
