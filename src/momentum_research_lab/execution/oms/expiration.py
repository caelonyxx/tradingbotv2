"""Deterministic expiry at the eligible execution boundary."""

from momentum_research_lab.domain.primitives import TimestampNs
from momentum_research_lab.execution.oms.models import OrderRecord, OrderState
from momentum_research_lab.execution.oms.order_manager import OrderManager


def expire_unfilled_orders(
    manager: OrderManager,
    boundary: TimestampNs,
    reason: str = "eligible next-open event unavailable",
) -> tuple[OrderRecord, ...]:
    """Expire active orders whose exact eligible open has passed without a valid reference."""
    expired: list[OrderRecord] = []
    for record in manager.orders:
        eligible = record.intent.eligible_execution_timestamp_ns
        if (
            record.state in (OrderState.ACKED, OrderState.PARTIALLY_FILLED)
            and not record.pending_cancel
            and record.pending_replacement is None
            and eligible is not None
            and eligible.value <= boundary.value
        ):
            expired.append(manager.expire(record.intent.order_id, boundary, reason))
    return tuple(expired)
