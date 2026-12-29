"""Independent Decimal reference model for Stage 8.3 accounting reconciliation.

This module intentionally imports no production portfolio or execution calculations.
It accepts primitive immutable fill facts and derives cash, inventory, cost basis,
realized PnL, fees and marked NAV from first principles.
"""

from dataclasses import dataclass
from decimal import Decimal, localcontext


@dataclass(frozen=True, slots=True)
class ReferenceFill:
    instrument_id: str
    side: str
    quantity: Decimal
    price: Decimal
    fee: Decimal

    def __post_init__(self) -> None:
        if not self.instrument_id.strip():
            raise ValueError("instrument identity must be nonempty")
        if self.side not in {"BUY", "SELL"}:
            raise ValueError("reference side must be BUY or SELL")
        if any(not value.is_finite() for value in (self.quantity, self.price, self.fee)):
            raise ValueError("reference fill values must be finite")
        if self.quantity <= 0 or self.price <= 0 or self.fee < 0:
            raise ValueError("reference quantity and price must be positive; fee nonnegative")


@dataclass(frozen=True, slots=True)
class ReferencePosition:
    quantity: Decimal
    cost_basis: Decimal
    realized_pnl: Decimal


@dataclass(frozen=True, slots=True)
class ReferenceLedger:
    initial_cash: Decimal
    cash: Decimal
    total_fees: Decimal
    realized_pnl: Decimal
    positions: tuple[tuple[str, ReferencePosition], ...]

    def position(self, instrument_id: str) -> ReferencePosition:
        for key, value in self.positions:
            if key == instrument_id:
                return value
        return ReferencePosition(Decimal(0), Decimal(0), Decimal(0))


@dataclass(frozen=True, slots=True)
class ReferenceValuation:
    inventory_value: Decimal
    unrealized_pnl: Decimal
    nav: Decimal
    total_pnl: Decimal


def replay_fills_independently(
    initial_cash: Decimal, fills: tuple[ReferenceFill, ...]
) -> ReferenceLedger:
    """Replay fills using scalar Decimal equations, independently of production code."""
    if not initial_cash.is_finite() or initial_cash < 0:
        raise ValueError("initial cash must be finite and nonnegative")
    cash = initial_cash
    fees = Decimal(0)
    realized_total = Decimal(0)
    positions: dict[str, ReferencePosition] = {}
    with localcontext() as ctx:
        ctx.prec = 34
        for fill in fills:
            old = positions.get(
                fill.instrument_id,
                ReferencePosition(Decimal(0), Decimal(0), Decimal(0)),
            )
            gross = fill.quantity * fill.price
            if fill.side == "BUY":
                debit = gross + fill.fee
                if debit > cash:
                    raise ValueError("reference replay purchase exceeds available cash")
                updated = ReferencePosition(
                    old.quantity + fill.quantity,
                    old.cost_basis + debit,
                    old.realized_pnl,
                )
                cash -= debit
            else:
                if fill.quantity > old.quantity:
                    raise ValueError("reference replay sale exceeds inventory")
                proceeds = gross - fill.fee
                if proceeds < 0:
                    raise ValueError("reference sale fee exceeds gross proceeds")
                allocated_basis = (
                    old.cost_basis
                    if fill.quantity == old.quantity
                    else old.cost_basis * fill.quantity / old.quantity
                )
                remaining_quantity = old.quantity - fill.quantity
                remaining_basis = (
                    Decimal(0)
                    if remaining_quantity == 0
                    else old.cost_basis - allocated_basis
                )
                realized = proceeds - allocated_basis
                updated = ReferencePosition(
                    remaining_quantity,
                    remaining_basis,
                    old.realized_pnl + realized,
                )
                cash += proceeds
                realized_total += realized
            fees += fill.fee
            positions[fill.instrument_id] = updated
    return ReferenceLedger(
        initial_cash,
        cash,
        fees,
        realized_total,
        tuple(sorted(positions.items())),
    )


def value_reference_ledger(
    ledger: ReferenceLedger, marks: tuple[tuple[str, Decimal], ...]
) -> ReferenceValuation:
    """Mark independently replayed inventory and calculate NAV/PnL conservation."""
    mark_map = dict(marks)
    if len(mark_map) != len(marks):
        raise ValueError("duplicate instrument mark")
    open_positions = tuple(
        (key, position)
        for key, position in ledger.positions
        if position.quantity > 0
    )
    required = {key for key, _ in open_positions}
    if required != set(mark_map):
        raise ValueError("marks must cover exactly the nonzero reference positions")
    if any(not value.is_finite() or value <= 0 for value in mark_map.values()):
        raise ValueError("marks must be finite and positive")
    with localcontext() as ctx:
        ctx.prec = 34
        inventory_value = sum(
            (position.quantity * mark_map[key] for key, position in open_positions),
            Decimal(0),
        )
        unrealized = sum(
            (
                position.quantity * mark_map[key] - position.cost_basis
                for key, position in open_positions
            ),
            Decimal(0),
        )
        nav = ledger.cash + inventory_value
        total_pnl = nav - ledger.initial_cash
    return ReferenceValuation(inventory_value, unrealized, nav, total_pnl)
