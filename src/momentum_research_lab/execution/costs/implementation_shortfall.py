"""Decision-price to execution-price implementation-shortfall decomposition."""

from dataclasses import dataclass
from decimal import Decimal, localcontext

from momentum_research_lab.domain.enums import OrderSide
from momentum_research_lab.domain.primitives import Price, Quantity


@dataclass(frozen=True, slots=True)
class ImplementationShortfall:
    price_shortfall: Decimal
    market_movement: Decimal
    execution_friction: Decimal
    total_with_commission: Decimal


def calculate_implementation_shortfall(
    quantity: Quantity,
    side: OrderSide,
    decision_reference_price: Price,
    execution_reference_price: Price,
    fill_price: Price,
    commission_amount: Decimal,
) -> ImplementationShortfall:
    if quantity.amount <= 0:
        raise ValueError("implementation shortfall requires positive fill quantity")
    if not commission_amount.is_finite() or commission_amount < 0:
        raise ValueError("commission must be finite and nonnegative")
    with localcontext() as ctx:
        ctx.prec = 34
        direction = Decimal(1) if side is OrderSide.BUY else Decimal(-1)
        price_shortfall = quantity.amount * direction * (
            fill_price.amount - decision_reference_price.amount
        )
        market_movement = quantity.amount * direction * (
            execution_reference_price.amount - decision_reference_price.amount
        )
        execution_friction = quantity.amount * direction * (
            fill_price.amount - execution_reference_price.amount
        )
        if price_shortfall != market_movement + execution_friction:
            raise ArithmeticError("implementation shortfall decomposition does not reconcile")
        return ImplementationShortfall(
            price_shortfall,
            market_movement,
            execution_friction,
            price_shortfall + commission_amount,
        )
