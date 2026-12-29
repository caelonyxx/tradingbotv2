from __future__ import annotations

"""Immutable simulated OMS order, transition, and checkpoint records."""

from dataclasses import dataclass
from decimal import Decimal
from enum import StrEnum

from momentum_research_lab.domain.enums import OrderSide
from momentum_research_lab.domain.identifiers import InstrumentId, OrderId, RunId, StrategyId
from momentum_research_lab.domain.orders import OrderIntent
from momentum_research_lab.domain.primitives import Quantity, TimestampNs
from momentum_research_lab.execution.oms.rejection import OrderRejection


class OrderState(StrEnum):
    NEW_PENDING = "NEW_PENDING"
    ACKED = "ACKED"
    PARTIALLY_FILLED = "PARTIALLY_FILLED"
    REPLACE_PENDING = "REPLACE_PENDING"
    CANCEL_PENDING = "CANCEL_PENDING"
    FILLED = "FILLED"
    CANCELED = "CANCELED"
    REJECTED = "REJECTED"
    EXPIRED = "EXPIRED"
    ORPHANED = "ORPHANED"
    UNKNOWN_RECONCILE = "UNKNOWN_RECONCILE"


class OmsAction(StrEnum):
    NEW = "NEW"
    VALIDATED = "VALIDATED"
    REJECT = "REJECT"
    FILL = "FILL"
    CANCEL_REQUEST = "CANCEL_REQUEST"
    CANCEL_ACK = "CANCEL_ACK"
    CANCEL_REJECT = "CANCEL_REJECT"
    REPLACE_REQUEST = "REPLACE_REQUEST"
    REPLACE_ACK = "REPLACE_ACK"
    REPLACE_REJECT = "REPLACE_REJECT"
    EXPIRE = "EXPIRE"
    MARK_ORPHANED = "MARK_ORPHANED"
    REQUIRE_RECONCILIATION = "REQUIRE_RECONCILIATION"


TERMINAL_STATES = frozenset(
    {OrderState.FILLED, OrderState.CANCELED, OrderState.REJECTED, OrderState.EXPIRED}
)


@dataclass(frozen=True, slots=True)
class OrderRecord:
    order_id: OrderId
    client_order_id: str
    original_client_order_id: str | None
    instrument_id: InstrumentId
    side: OrderSide
    strategy_id: StrategyId
    run_id: RunId
    proposal_id: str
    idempotency_key: str
    created_at_ns: TimestampNs
    eligible_at_ns: TimestampNs
    execution_model_id: str
    intent: OrderIntent
    state: OrderState
    requested_quantity: Quantity
    cumulative_filled_quantity: Quantity
    leaves_quantity: Quantity
    replacement_sequence: int = 0
    prior_state: OrderState | None = None
    rejection_reason: str | None = None
    cancel_requested: bool = False
    pending_replace: ReplaceRequest | None = None

    def __post_init__(self) -> None:
        for name in ("client_order_id", "proposal_id", "idempotency_key", "execution_model_id"):
            if not getattr(self, name).strip():
                raise ValueError(f"{name} must be nonempty")
        if self.original_client_order_id is not None and not self.original_client_order_id.strip():
            raise ValueError("original client order ID must be nonempty when supplied")
        if self.intent.order_id != self.order_id or self.intent.instrument_id != self.instrument_id:
            raise ValueError("order record identity must match its canonical intent")
        if self.requested_quantity.amount != (
            self.cumulative_filled_quantity.amount + self.leaves_quantity.amount
        ):
            raise ValueError("requested quantity must equal cumulative fills plus leaves")
        if self.replacement_sequence < 0:
            raise ValueError("replacement sequence must be nonnegative")
        if self.state is OrderState.REJECTED and not self.rejection_reason:
            raise ValueError("rejected order requires a reason")
        if self.cumulative_filled_quantity.amount < 0 or self.leaves_quantity.amount < 0:
            raise ValueError("order quantities must be nonnegative")


@dataclass(frozen=True, slots=True)
class OrderTransition:
    transition_id: str
    order_id: OrderId
    previous_state: OrderState
    event_type: OmsAction
    next_state: OrderState
    event_id: str
    timestamp_ns: TimestampNs
    filled_quantity_before: Decimal
    filled_quantity_after: Decimal
    leaves_quantity_before: Decimal
    leaves_quantity_after: Decimal
    reason: str
    transition_version: int = 1

    def __post_init__(self) -> None:
        if not self.transition_id.strip() or not self.event_id.strip():
            raise ValueError("transition and event identities must be nonempty")
        if not self.reason.strip():
            raise ValueError("transition reason must be nonempty")
        if self.transition_version != 1:
            raise ValueError("unsupported OMS transition version")
        for value in (
            self.filled_quantity_before,
            self.filled_quantity_after,
            self.leaves_quantity_before,
            self.leaves_quantity_after,
        ):
            if not isinstance(value, Decimal) or not value.is_finite() or value < 0:
                raise ValueError("transition quantities must be finite nonnegative Decimal")


@dataclass(frozen=True, slots=True)
class ReplaceRequest:
    original_client_order_id: str
    new_client_order_id: str
    replacement_sequence: int
    requested_leaves_quantity: Quantity

    def __post_init__(self) -> None:
        if not self.original_client_order_id.strip() or not self.new_client_order_id.strip():
            raise ValueError("replace client order IDs must be nonempty")
        if self.original_client_order_id == self.new_client_order_id:
            raise ValueError("replacement client order ID must differ from original")
        if self.replacement_sequence < 1:
            raise ValueError("replacement sequence must be positive")


@dataclass(frozen=True, slots=True)
class OrderManagerSnapshot:
    schema_version: int
    orders: tuple[OrderRecord, ...]
    transitions: tuple[OrderTransition, ...]
    fill_digests: tuple[tuple[str, str], ...]
    fill_records: tuple[object, ...]
    rejections: tuple[OrderRejection, ...] = ()

    def __post_init__(self) -> None:
        if self.schema_version != 1:
            raise ValueError("unsupported OMS snapshot version")
        order_ids = tuple(str(item.order_id) for item in self.orders)
        if order_ids != tuple(sorted(set(order_ids))):
            raise ValueError("OMS snapshot orders must be unique and sorted")
        fill_ids = tuple(item[0] for item in self.fill_digests)
        if len(fill_ids) != len(set(fill_ids)):
            raise ValueError("OMS snapshot fill IDs must be unique")
