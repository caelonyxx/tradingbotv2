"""OMS-to-ledger fill and quantity reconciliation."""

from dataclasses import dataclass
from decimal import Decimal

from momentum_research_lab.execution.oms.fills import SimulatedFill
from momentum_research_lab.execution.oms.order_records import OrderRecord


@dataclass(frozen=True, slots=True)
class OmsReconciliation:
    order_count: int
    fill_count: int
    quantity_mismatches: tuple[str, ...]
    missing_order_fills: tuple[str, ...]

    @property
    def passed(self) -> bool:
        return not self.quantity_mismatches and not self.missing_order_fills


def reconcile_orders(
    orders: tuple[OrderRecord, ...], fills: tuple[SimulatedFill, ...]
) -> OmsReconciliation:
    by_order: dict[str, Decimal] = {}
    for item in fills:
        key = str(item.fill.order_id)
        by_order[key] = by_order.get(key, Decimal(0)) + item.fill.fill_quantity.amount
    mismatches: list[str] = []
    missing: list[str] = []
    for order in orders:
        key = str(order.order_id)
        applied = by_order.get(key, Decimal(0))
        if applied != order.cumulative_filled_quantity.amount:
            mismatches.append(key)
        if order.cumulative_filled_quantity.amount > 0 and applied == 0:
            missing.append(key)
    return OmsReconciliation(len(orders), len(fills), tuple(sorted(mismatches)), tuple(sorted(missing)))
