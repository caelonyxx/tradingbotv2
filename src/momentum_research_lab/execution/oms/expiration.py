"""Explicit next-open order expiration policy."""

from dataclasses import dataclass

from momentum_research_lab.domain.primitives import TimestampNs
from momentum_research_lab.execution.oms.order_records import (
    TERMINAL_STATES,
    OrderRecord,
)


@dataclass(frozen=True, slots=True)
class ExpirationDecision:
    expired: bool
    reason: str


def evaluate_expiration(
    order: OrderRecord, boundary: TimestampNs, *, valid_open_available: bool
) -> ExpirationDecision:
    if order.state in TERMINAL_STATES:
        return ExpirationDecision(False, "order is already terminal")
    if boundary.value < order.eligible_at_ns.value:
        return ExpirationDecision(False, "execution boundary has not arrived")
    if valid_open_available:
        return ExpirationDecision(False, "valid eligible opening observation is available")
    return ExpirationDecision(True, "eligible next-open observation is missing or invalid")
