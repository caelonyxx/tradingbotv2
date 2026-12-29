"""Weighted-average cost-basis calculations using Decimal only."""

from dataclasses import dataclass
from decimal import Decimal, localcontext


@dataclass(frozen=True, slots=True)
class CostBasisResult:
    quantity: Decimal
    cost_basis: Decimal
    average_cost: Decimal | None
    realized_pnl_delta: Decimal


def purchase_cost_basis(
    old_quantity: Decimal,
    old_cost_basis: Decimal,
    quantity: Decimal,
    fill_price: Decimal,
    fee: Decimal,
) -> CostBasisResult:
    _validate_nonnegative(old_quantity, old_cost_basis, quantity, fee)
    if quantity <= 0 or fill_price <= 0:
        raise ValueError("purchase quantity and fill price must be positive")
    with localcontext() as ctx:
        ctx.prec = 34
        new_quantity = old_quantity + quantity
        new_basis = old_cost_basis + quantity * fill_price + fee
        return CostBasisResult(
            new_quantity, new_basis, new_basis / new_quantity, Decimal(0)
        )


def sale_cost_basis(
    old_quantity: Decimal,
    old_cost_basis: Decimal,
    quantity: Decimal,
    fill_price: Decimal,
    fee: Decimal,
) -> CostBasisResult:
    _validate_nonnegative(old_quantity, old_cost_basis, quantity, fee)
    if quantity <= 0 or fill_price <= 0:
        raise ValueError("sale quantity and fill price must be positive")
    if quantity > old_quantity:
        raise ValueError("sale quantity exceeds available inventory")
    if old_quantity == 0:
        raise ValueError("cannot sell an empty position")
    with localcontext() as ctx:
        ctx.prec = 34
        allocated = (
            old_cost_basis
            if quantity == old_quantity
            else old_cost_basis * quantity / old_quantity
        )
        remaining_quantity = old_quantity - quantity
        remaining_basis = (
            Decimal(0) if remaining_quantity == 0 else old_cost_basis - allocated
        )
        realized = quantity * fill_price - fee - allocated
        average = None if remaining_quantity == 0 else remaining_basis / remaining_quantity
        return CostBasisResult(remaining_quantity, remaining_basis, average, realized)


def _validate_nonnegative(*values: Decimal) -> None:
    if any(not value.is_finite() or value < 0 for value in values):
        raise ValueError("cost-basis inputs must be finite and nonnegative")
