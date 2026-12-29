"""Exact OMS-to-ledger quantity and fill reconciliation."""

from dataclasses import dataclass
from decimal import Decimal, localcontext
from hashlib import sha256

from momentum_research_lab.domain.identifiers import InstrumentId
from momentum_research_lab.execution.oms.order_manager import OrderManager
from momentum_research_lab.infrastructure.serialization import canonical_json_bytes
from momentum_research_lab.portfolio.ledger import PortfolioLedger


@dataclass(frozen=True, slots=True)
class OmsReconciliation:
    order_count: int
    fill_count: int
    ledger_sequence: int
    reconciled: bool
    order_quantity_differences: tuple[tuple[str, Decimal], ...]
    missing_ledger_fill_ids: tuple[str, ...]
    conflicting_ledger_fill_ids: tuple[str, ...]
    untracked_ledger_fill_ids: tuple[str, ...]
    inventory_differences: tuple[tuple[str, Decimal], ...]


def reconcile_oms(manager: OrderManager, ledger: PortfolioLedger) -> OmsReconciliation:
    fill_by_order: dict[str, Decimal] = {}
    signed_inventory: dict[str, Decimal] = {
        str(position.instrument_id): position.quantity
        for position in manager.initial_positions
        if position.quantity != 0
    }
    missing: list[str] = []
    conflicting: list[str] = []
    applied = dict(ledger.state.applied_fills)
    for item in manager.fills:
        fill = item.fill
        fill_id = str(fill.fill_id)
        digest = sha256(canonical_json_bytes(fill)).hexdigest()
        if fill_id not in applied:
            missing.append(fill_id)
        elif applied[fill_id] != digest:
            conflicting.append(fill_id)
        order_key = str(fill.order_id)
        fill_by_order[order_key] = (
            fill_by_order.get(order_key, Decimal(0)) + fill.fill_quantity.amount
        )
        signed = (
            fill.fill_quantity.amount if fill.side.value == "BUY" else -fill.fill_quantity.amount
        )
        instrument_key = str(fill.instrument_id)
        signed_inventory[instrument_key] = signed_inventory.get(instrument_key, Decimal(0)) + signed
    manager_fill_ids = {str(item.fill.fill_id) for item in manager.fills}
    untracked = sorted(set(applied) - manager_fill_ids - set(manager.initial_applied_fill_ids))
    order_differences: list[tuple[str, Decimal]] = []
    for order in manager.orders:
        key = str(order.intent.order_id)
        total = fill_by_order.get(key, Decimal(0))
        if total != order.cumulative_filled_quantity.amount:
            order_differences.append((key, order.cumulative_filled_quantity.amount - total))
    inventory_differences: list[tuple[str, Decimal]] = []
    with localcontext() as ctx:
        ctx.prec = 34
        for position in ledger.state.positions:
            key = str(position.instrument_id)
            expected = signed_inventory.get(key, Decimal(0))
            if position.quantity != expected:
                inventory_differences.append((key, position.quantity - expected))
        for key, expected in signed_inventory.items():
            if ledger.position(InstrumentId(key)) is None and expected != 0:
                inventory_differences.append((key, -expected))
    return OmsReconciliation(
        len(manager.orders),
        len(manager.fills),
        ledger.state.ledger_sequence,
        not (order_differences or missing or conflicting or untracked or inventory_differences),
        tuple(order_differences),
        tuple(sorted(missing)),
        tuple(sorted(conflicting)),
        tuple(untracked),
        tuple(inventory_differences),
    )
