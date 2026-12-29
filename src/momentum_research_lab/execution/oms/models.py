"""Immutable Stage 6.4 OMS records and stable serialized lifecycle values."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from enum import StrEnum
from typing import TYPE_CHECKING

from momentum_research_lab.domain.orders import Fill, OrderIntent
from momentum_research_lab.domain.primitives import Price, Quantity, TimestampNs
from momentum_research_lab.engine.events.idempotency import IdempotencySnapshot
from momentum_research_lab.execution.costs.attribution import ExecutionCostReport
from momentum_research_lab.portfolio.positions import PositionState

if TYPE_CHECKING:
    from momentum_research_lab.execution.oms.batch import BatchExecutionResult, PendingBatchPlan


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


class LifecycleEvent(StrEnum):
    CREATED = "CREATED"
    VALIDATED = "VALIDATED"
    REJECT = "REJECT"
    PARTIAL_FILL = "PARTIAL_FILL"
    FULL_FILL = "FULL_FILL"
    CANCEL_REQUEST = "CANCEL_REQUEST"
    CANCEL_ACK = "CANCEL_ACK"
    REPLACE_REQUEST = "REPLACE_REQUEST"
    REPLACE_ACK = "REPLACE_ACK"
    REPLACE_ACK_PARTIAL = "REPLACE_ACK_PARTIAL"
    REPLACE_REJECT = "REPLACE_REJECT"
    REPLACE_REJECT_PARTIAL = "REPLACE_REJECT_PARTIAL"
    EXECUTION_REJECT = "EXECUTION_REJECT"
    MARK_ORPHANED = "MARK_ORPHANED"
    MARK_UNKNOWN = "MARK_UNKNOWN"
    RECONCILED_PARTIAL = "RECONCILED_PARTIAL"
    EXPIRE = "EXPIRE"
    RECONCILED = "RECONCILED"


class OrderRejectionCode(StrEnum):
    INVALID_INSTRUMENT = "INVALID_INSTRUMENT"
    INACTIVE_INSTRUMENT = "INACTIVE_INSTRUMENT"
    UNKNOWN_HISTORICAL_CONSTRAINTS = "UNKNOWN_HISTORICAL_CONSTRAINTS"
    INVALID_QUANTITY_STEP = "INVALID_QUANTITY_STEP"
    BELOW_MINIMUM_QUANTITY = "BELOW_MINIMUM_QUANTITY"
    BELOW_MINIMUM_NOTIONAL = "BELOW_MINIMUM_NOTIONAL"
    INSUFFICIENT_CASH = "INSUFFICIENT_CASH"
    INSUFFICIENT_INVENTORY = "INSUFFICIENT_INVENTORY"
    INVALID_REFERENCE_PRICE = "INVALID_REFERENCE_PRICE"
    MISSING_OPEN_PRICE = "MISSING_OPEN_PRICE"
    INVALID_PROPOSAL = "INVALID_PROPOSAL"
    FUTURE_DATA_VIOLATION = "FUTURE_DATA_VIOLATION"
    EXPIRED_ORDER = "EXPIRED_ORDER"
    UNSUPPORTED_ORDER_TYPE = "UNSUPPORTED_ORDER_TYPE"
    INVALID_ACCOUNT_CURRENCY = "INVALID_ACCOUNT_CURRENCY"
    RECONCILIATION_FAILURE = "RECONCILIATION_FAILURE"


@dataclass(frozen=True, slots=True)
class PendingReplacement:
    new_client_order_id: str
    replacement_sequence: int
    requested_leaves_quantity: Quantity
    requested_at_ns: TimestampNs

    def __post_init__(self) -> None:
        if not self.new_client_order_id.strip():
            raise ValueError("replacement client order ID must be nonempty")
        if (
            isinstance(self.replacement_sequence, bool)
            or not isinstance(self.replacement_sequence, int)
            or self.replacement_sequence < 1
        ):
            raise ValueError("replacement sequence must be positive")
        if self.requested_leaves_quantity.amount <= 0:
            raise ValueError("replacement leaves quantity must be positive")


@dataclass(frozen=True, slots=True)
class OrderRecord:
    intent: OrderIntent
    client_order_id: str
    original_client_order_id: str | None
    state: OrderState
    accepted_quantity: Quantity
    cumulative_filled_quantity: Quantity
    leaves_quantity: Quantity
    created_at_ns: TimestampNs
    updated_at_ns: TimestampNs
    fill_ids: tuple[str, ...] = ()
    average_fill_price: Price | None = None
    replacement_sequence: int = 0
    pending_cancel: bool = False
    pending_replacement: PendingReplacement | None = None
    rejection_code: OrderRejectionCode | None = None
    rejection_reason: str | None = None

    def __post_init__(self) -> None:
        if not self.client_order_id.strip():
            raise ValueError("client order ID must be nonempty")
        if self.original_client_order_id is not None and not self.original_client_order_id.strip():
            raise ValueError("original client order ID must be nonempty")
        if self.updated_at_ns.value < self.created_at_ns.value:
            raise ValueError("order update timestamp cannot precede creation")
        if (
            isinstance(self.replacement_sequence, bool)
            or not isinstance(self.replacement_sequence, int)
            or self.replacement_sequence < 0
        ):
            raise ValueError("order replacement sequence must be a nonnegative integer")
        if not isinstance(self.pending_cancel, bool):
            raise ValueError("pending cancel flag must be boolean")
        if any(not isinstance(fill_id, str) or not fill_id.strip() for fill_id in self.fill_ids):
            raise ValueError("order fill IDs must be nonempty strings")
        if self.cumulative_filled_quantity.amount + self.leaves_quantity.amount != (
            self.accepted_quantity.amount
        ):
            raise ValueError("accepted quantity must equal cumulative fills plus leaves")
        if self.cumulative_filled_quantity.amount < 0 or self.leaves_quantity.amount < 0:
            raise ValueError("order fill and leaves quantities must be nonnegative")
        if self.accepted_quantity.amount > self.intent.requested_quantity.amount:
            raise ValueError("accepted quantity cannot exceed original requested quantity")
        if len(self.fill_ids) != len(set(self.fill_ids)):
            raise ValueError("order fill IDs must be unique")
        if self.pending_cancel and self.state not in (
            OrderState.CANCEL_PENDING,
            OrderState.PARTIALLY_FILLED,
        ):
            raise ValueError("pending cancel flag requires an active cancel lifecycle state")
        if self.pending_replacement is not None and self.pending_cancel:
            raise ValueError("cancel and replacement cannot both be pending")
        if self.state is OrderState.CANCEL_PENDING and not self.pending_cancel:
            raise ValueError("CANCEL_PENDING state requires a pending cancel flag")
        if self.state is OrderState.REPLACE_PENDING and self.pending_replacement is None:
            raise ValueError("REPLACE_PENDING state requires a pending replacement")
        if self.state in (OrderState.NEW_PENDING, OrderState.REJECTED):
            if self.accepted_quantity.amount != 0 or self.leaves_quantity.amount != 0:
                raise ValueError("unaccepted order cannot carry accepted or leaves quantity")
        if (
            self.state in (OrderState.FILLED, OrderState.CANCELED, OrderState.EXPIRED)
            and self.leaves_quantity.amount != 0
        ):
            raise ValueError(
                "filled order, canceled order, or expired order must have zero leaves quantity"
            )
        if self.state is OrderState.REJECTED:
            if (
                self.rejection_code is None
                or not self.rejection_reason
                or not self.rejection_reason.strip()
            ):
                raise ValueError("rejected order requires a structured reason")
        if self.pending_replacement is not None and self.state is not OrderState.REPLACE_PENDING:
            raise ValueError("pending replacement requires REPLACE_PENDING state")


@dataclass(frozen=True, slots=True)
class OrderTransition:
    order_id: str
    previous_state: OrderState | None
    event_type: LifecycleEvent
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
        if not self.order_id.strip() or not self.event_id.strip() or not self.reason.strip():
            raise ValueError("order transition identities and reason must be nonempty")
        if (
            isinstance(self.transition_version, bool)
            or not isinstance(self.transition_version, int)
            or self.transition_version != 1
        ):
            raise ValueError("unsupported order transition version")
        quantities = (
            self.filled_quantity_before,
            self.filled_quantity_after,
            self.leaves_quantity_before,
            self.leaves_quantity_after,
        )
        if any(not value.is_finite() or value < 0 for value in quantities):
            raise ValueError("transition quantities must be finite and nonnegative")
        if self.filled_quantity_after < self.filled_quantity_before:
            raise ValueError("cumulative filled quantity cannot decrease")
        if self.leaves_quantity_after > self.leaves_quantity_before and self.event_type not in (
            LifecycleEvent.REPLACE_ACK,
            LifecycleEvent.VALIDATED,
        ):
            raise ValueError("leaves quantity cannot increase outside a replacement")


@dataclass(frozen=True, slots=True)
class SimulatedFillRecord:
    fill: Fill
    idempotency_key: str
    reference_price: Price
    market_data_event_id: str
    execution_model_id: str
    execution_model_version: str
    dataset_revision_id: str
    cost_report: ExecutionCostReport

    def __post_init__(self) -> None:
        if not self.idempotency_key.strip():
            raise ValueError("fill requires its originating order idempotency key")
        if not self.market_data_event_id.strip():
            raise ValueError("fill requires a market-data event reference")
        if not self.execution_model_id.strip() or not self.execution_model_version.strip():
            raise ValueError("fill model identity must be nonempty")
        if not self.dataset_revision_id.strip():
            raise ValueError("fill dataset revision must be nonempty")
        if self.cost_report.fill_id != self.fill.fill_id:
            raise ValueError("cost report fill identity mismatch")
        if self.cost_report.fill_price != self.fill.fill_price:
            raise ValueError("cost report fill price mismatch")
        if self.cost_report.commission_amount != self.fill.fee:
            raise ValueError("cost report commission mismatch")


@dataclass(frozen=True, slots=True)
class OmsCheckpoint:
    schema_version: int
    orders: tuple[OrderRecord, ...]
    fills: tuple[SimulatedFillRecord, ...]
    transitions: tuple[OrderTransition, ...]
    event_digests: tuple[tuple[str, str], ...]
    stage4_idempotency_entries: tuple[tuple[str, str | None, str], ...] = ()
    pending_batch_plans: tuple[PendingBatchPlan, ...] = ()
    initial_positions: tuple[PositionState, ...] = ()
    initial_applied_fill_ids: tuple[str, ...] = ()
    completed_batch_results: tuple[BatchExecutionResult, ...] = ()

    def __post_init__(self) -> None:
        if (
            isinstance(self.schema_version, bool)
            or not isinstance(self.schema_version, int)
            or self.schema_version != 1
        ):
            raise ValueError("unsupported OMS checkpoint schema version")
        order_ids = tuple(str(item.intent.order_id) for item in self.orders)
        if order_ids != tuple(sorted(set(order_ids))):
            raise ValueError("OMS checkpoint orders must be unique and canonically ordered")
        fill_ids = tuple(str(item.fill.fill_id) for item in self.fills)
        if len(fill_ids) != len(set(fill_ids)):
            raise ValueError("OMS checkpoint fill IDs must be unique")
        fill_ids_sorted = tuple(sorted(fill_ids))
        if fill_ids != fill_ids_sorted:
            raise ValueError("OMS checkpoint fills must be canonically ordered")
        transition_ids = tuple(item.event_id for item in self.transitions)
        if len(transition_ids) != len(set(transition_ids)):
            raise ValueError("OMS checkpoint transition IDs must be unique")
        event_ids = tuple(item[0] for item in self.event_digests)
        if event_ids != tuple(sorted(set(event_ids))):
            raise ValueError("OMS checkpoint event IDs must be unique and canonically ordered")
        for event_id, digest in self.event_digests:
            if (
                not event_id
                or len(digest) != 64
                or any(character not in "0123456789abcdef" for character in digest)
            ):
                raise ValueError("OMS checkpoint event digest is invalid")
        IdempotencySnapshot(1, self.stage4_idempotency_entries)
        initial_ids = tuple(str(item.instrument_id) for item in self.initial_positions)
        if initial_ids != tuple(sorted(set(initial_ids))):
            raise ValueError(
                "OMS checkpoint initial positions must be unique and canonically ordered"
            )
        if self.initial_applied_fill_ids != tuple(sorted(set(self.initial_applied_fill_ids))):
            raise ValueError(
                "OMS checkpoint baseline fill IDs must be unique and canonically ordered"
            )
        completed_ids = tuple(item.batch_id for item in self.completed_batch_results)
        if completed_ids != tuple(sorted(set(completed_ids))):
            raise ValueError(
                "OMS checkpoint completed batch results must be unique and canonically ordered"
            )
        pending_batch_ids = tuple(
            getattr(getattr(item, "batch", None), "batch_id", "")
            for item in self.pending_batch_plans
        )
        if any(not item for item in pending_batch_ids) or len(pending_batch_ids) != len(
            set(pending_batch_ids)
        ):
            raise ValueError("OMS checkpoint pending batch plans must have unique batch IDs")
