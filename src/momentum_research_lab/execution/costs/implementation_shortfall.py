"""Decision-to-fill implementation-shortfall decomposition."""

from dataclasses import dataclass
from decimal import Decimal, localcontext

from momentum_research_lab.domain.enums import OrderSide
from momentum_research_lab.domain.primitives import Price, Quantity


@dataclass(frozen=True, slots=True)
class ImplementationShortfall:
    quantity: Quantity
    side: OrderSide
    decision_reference_price: Price
    execution_reference_price: Price
    fill_price: Price
    commission_amount: Decimal
    price_shortfall: Decimal
    market_movement_cost: Decimal
    execution_friction_cost: Decimal
    total_shortfall: Decimal

    def __post_init__(self) -> None:
        if self.quantity.amount <= 0:
            raise ValueError("implementation shortfall requires positive filled quantity")
        if not self.commission_amount.is_finite() or self.commission_amount < 0:
            raise ValueError("commission must be finite and nonnegative")
        for name in (
            "price_shortfall",
            "market_movement_cost",
            "execution_friction_cost",
            "total_shortfall",
        ):
            value = getattr(self, name)
            if not value.is_finite():
                raise ValueError(f"{name} must be finite")
        if self.price_shortfall != self.market_movement_cost + self.execution_friction_cost:
            raise ValueError("price shortfall must equal market movement plus execution friction")
        if self.total_shortfall != self.price_shortfall + self.commission_amount:
            raise ValueError("total shortfall must include commission exactly once")


def calculate_implementation_shortfall(
    quantity: Quantity,
    side: OrderSide,
    decision_reference_price: Price,
    execution_reference_price: Price,
    fill_price: Price,
    commission_amount: Decimal,
) -> ImplementationShortfall:
    """Calculate price movement, execution friction and fee attribution in quote currency."""
    if quantity.amount <= 0:
        raise ValueError("implementation shortfall requires positive filled quantity")
    if not commission_amount.is_finite() or commission_amount < 0:
        raise ValueError("commission must be finite and nonnegative")
    direction = Decimal(1) if side is OrderSide.BUY else Decimal(-1)
    with localcontext() as ctx:
        ctx.prec = 34
        price_shortfall = (
            quantity.amount * direction * (fill_price.amount - decision_reference_price.amount)
        )
        market_movement = (
            quantity.amount
            * direction
            * (execution_reference_price.amount - decision_reference_price.amount)
        )
        execution_friction = (
            quantity.amount * direction * (fill_price.amount - execution_reference_price.amount)
        )
        total = price_shortfall + commission_amount
    return ImplementationShortfall(
        quantity,
        side,
        decision_reference_price,
        execution_reference_price,
        fill_price,
        commission_amount,
        price_shortfall,
        market_movement,
        execution_friction,
        total,
    )
