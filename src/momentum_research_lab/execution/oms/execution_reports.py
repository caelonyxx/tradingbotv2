"""Immutable OMS execution and leaves-quantity projections."""

from dataclasses import dataclass
from decimal import Decimal

from momentum_research_lab.domain.identifiers import OrderId
from momentum_research_lab.domain.primitives import Price, Quantity, TimestampNs
from momentum_research_lab.execution.oms.order_records import OrderState


@dataclass(frozen=True, slots=True)
class OmsExecutionReport:
    order_id: OrderId
    state: OrderState
    requested_quantity: Quantity
    cumulative_filled_quantity: Quantity
    leaves_quantity: Quantity
    average_fill_price: Price | None
    created_at_ns: TimestampNs
    updated_at_ns: TimestampNs
    rejection_reason: str | None = None

    def __post_init__(self) -> None:
        if self.requested_quantity.amount != (
            self.cumulative_filled_quantity.amount + self.leaves_quantity.amount
        ):
            raise ValueError("execution report quantity conservation failed")
        if self.updated_at_ns.value < self.created_at_ns.value:
            raise ValueError("execution report timestamp regressed")
        if self.state is OrderState.REJECTED and not self.rejection_reason:
            raise ValueError("rejected execution report requires a reason")
