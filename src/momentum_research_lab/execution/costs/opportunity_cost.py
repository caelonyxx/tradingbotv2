"""Explicitly labeled opportunity-cost estimates for unfilled order quantity."""

from dataclasses import dataclass
from decimal import Decimal, localcontext

from momentum_research_lab.domain.enums import OrderSide
from momentum_research_lab.domain.primitives import Currency, Price, Quantity
from momentum_research_lab.execution.costs.base import CostStatus


@dataclass(frozen=True, slots=True)
class OpportunityCostResult:
    status: CostStatus
    amount: Decimal | None
    currency: Currency
    reason: str


def calculate_opportunity_cost(
    unfilled_quantity: Quantity,
    side: OrderSide,
    decision_reference_price: Price,
    evaluation_price: Price | None,
    currency: Currency,
) -> OpportunityCostResult:
    if unfilled_quantity.amount == 0:
        return OpportunityCostResult(
            CostStatus.NOT_APPLICABLE, Decimal(0), currency, "no unfilled quantity"
        )
    if unfilled_quantity.amount < 0:
        raise ValueError("unfilled quantity cannot be negative")
    if evaluation_price is None:
        return OpportunityCostResult(
            CostStatus.UNAVAILABLE, None, currency, "evaluation price is unavailable"
        )
    with localcontext() as ctx:
        ctx.prec = 34
        direction = Decimal(1) if side is OrderSide.BUY else Decimal(-1)
        amount = unfilled_quantity.amount * direction * (
            evaluation_price.amount - decision_reference_price.amount
        )
    return OpportunityCostResult(
        CostStatus.ESTIMATED, amount, currency, "estimated against supplied evaluation price"
    )
