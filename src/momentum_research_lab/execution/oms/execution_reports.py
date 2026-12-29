"""Read-only execution reports derived from OMS order state."""

from dataclasses import dataclass

from momentum_research_lab.domain.primitives import Price, Quantity, TimestampNs
from momentum_research_lab.execution.oms.models import OrderState


@dataclass(frozen=True, slots=True)
class OrderExecutionReport:
    order_id: str
    state: OrderState
    accepted_quantity: Quantity
    cumulative_filled_quantity: Quantity
    leaves_quantity: Quantity
    average_fill_price: Price | None
    created_at_ns: TimestampNs
    updated_at_ns: TimestampNs
    rejection_code: str | None = None
    rejection_reason: str | None = None
    requested_quantity: Quantity | None = None
    target_deviation_quantity: Quantity | None = None

    def __post_init__(self) -> None:
        if not self.order_id.strip():
            raise ValueError("execution report order ID must be nonempty")
        if self.cumulative_filled_quantity.amount + self.leaves_quantity.amount != (
            self.accepted_quantity.amount
        ):
            raise ValueError("execution report quantities do not reconcile")
        if self.updated_at_ns.value < self.created_at_ns.value:
            raise ValueError("execution report update timestamp precedes creation")
        requested = self.requested_quantity or Quantity(
            self.accepted_quantity.amount + self.leaves_quantity.amount
        )
        deviation = self.target_deviation_quantity or Quantity(
            requested.amount - self.cumulative_filled_quantity.amount
        )
        if requested.amount < self.accepted_quantity.amount:
            raise ValueError("execution report requested quantity is below accepted quantity")
        if deviation.amount != requested.amount - self.cumulative_filled_quantity.amount:
            raise ValueError("execution report target deviation does not reconcile")
        object.__setattr__(self, "requested_quantity", requested)
        object.__setattr__(self, "target_deviation_quantity", deviation)
        if self.state is OrderState.REJECTED and (
            not self.rejection_code or not self.rejection_reason
        ):
            raise ValueError("rejected execution report requires a structured reason")
