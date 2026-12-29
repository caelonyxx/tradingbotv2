"""Decision-time target sizing and deterministic quantity deltas."""

from decimal import Decimal, localcontext

from momentum_research_lab.domain.primitives import Price
from momentum_research_lab.execution.precision import round_down_to_step


def target_quantity(
    weight: Decimal, nav: Decimal, decision_price: Price, quantity_step: Decimal
) -> Decimal:
    if not weight.is_finite() or weight < 0 or weight > 1:
        raise ValueError("target weight must be finite and between zero and one")
    if not nav.is_finite() or nav <= 0:
        raise ValueError("decision NAV must be finite and positive")
    with localcontext() as ctx:
        ctx.prec = 34
        notional = weight * nav
        raw_quantity = notional / decision_price.amount
        return round_down_to_step(raw_quantity, quantity_step)


def order_delta(target: Decimal, current: Decimal, quantity_step: Decimal) -> Decimal:
    if any(not value.is_finite() or value < 0 for value in (target, current)):
        raise ValueError("target and current quantities must be finite and nonnegative")
    with localcontext() as ctx:
        ctx.prec = 34
        return round_down_to_step(abs(target - current), quantity_step)
