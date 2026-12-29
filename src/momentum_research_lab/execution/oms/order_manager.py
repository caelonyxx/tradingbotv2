"""Deterministic OMS coordinator with scheduler-gated fill application."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace
from decimal import ROUND_DOWN, Decimal, localcontext
from hashlib import sha256
from typing import TYPE_CHECKING

from momentum_research_lab.domain.enums import EventType, LiquidityFlag, OrderSide, OrderType
from momentum_research_lab.domain.events import EVENT_ENVELOPE_SCHEMA_VERSION, EventEnvelope
from momentum_research_lab.domain.identifiers import EventId, FillId, InstrumentId, OrderId, SourceId
from momentum_research_lab.domain.instruments import InstrumentIdentity
from momentum_research_lab.domain.orders import Fill, OrderIntent
from momentum_research_lab.domain.primitives import Currency, Price, Quantity, TimestampNs
from momentum_research_lab.engine.events.handlers import HandlerRegistration
from momentum_research_lab.engine.events.idempotency import IdempotencyLedger, IdempotencySnapshot
from momentum_research_lab.engine.events.payloads import (
    OrderBatchReadyPayload,
    OrderLifecyclePayload,
    SimulatedFillPayload,
)
from momentum_research_lab.engine.events.results import (
    DispatchResult,
    HandlerResult,
    StateTransitionProposal,
)
from momentum_research_lab.engine.scheduler.scheduler import EventScheduler, SchedulerStep
from momentum_research_lab.execution.costs.attribution import build_execution_cost_report
from momentum_research_lab.execution.execution_batches import ExecutionBatch
from momentum_research_lab.execution.costs.cost_models import (
    ExecutionCostEngine,
    ExecutionCostScenario,
    ExecutionCostScenarioName,
)
from momentum_research_lab.execution.oms.fill_models import (
    FillModel,
    FillModelContext,
    NextOpenAssumedFullFill,
)
from momentum_research_lab.execution.oms.batch import (
    BatchCashSnapshot,
    BatchExecutionResult,
    BuyAffordabilityDecision,
    PendingBatchPlan,
    PostExecutionAccountSnapshot,
)
from momentum_research_lab.execution.oms.execution_reports import OrderExecutionReport
from momentum_research_lab.execution.oms.history import OrderHistory
from momentum_research_lab.execution.oms.idempotency import FillIdempotencyLedger
from momentum_research_lab.execution.oms.models import (
    LifecycleEvent,
    OmsCheckpoint,
    OrderRecord,
    OrderRejectionCode,
    OrderState,
    OrderTransition,
    PendingReplacement,
    SimulatedFillRecord,
)
from momentum_research_lab.execution.oms.state_machine import OrderStateMachine, TERMINAL_STATES
from momentum_research_lab.execution.prices import ExecutionPrice
from momentum_research_lab.infrastructure.serialization import canonical_json_bytes
from momentum_research_lab.portfolio.ledger import PortfolioLedger
from momentum_research_lab.portfolio.snapshots import build_snapshot
from momentum_research_lab.portfolio.valuation import ValuationError, ValuationMark, ValuationMode

if TYPE_CHECKING:
    from momentum_research_lab.execution.oms.reconciliation import OmsReconciliation


class OrderManager:
    """Single-writer order lifecycle owner; the ledger remains the financial-state owner."""

    handler_id = "stage-6.4-oms-fill-processor"
    lifecycle_handler_id = "stage-6.4-oms-lifecycle-processor"
    batch_handler_id = "stage-6.4-oms-buy-batch-processor"

    def __init__(
        self,
        ledger: PortfolioLedger,
        scheduler: EventScheduler,
        identity_resolver: Callable[[InstrumentId], InstrumentIdentity],
        *,
        fill_model: FillModel | None = None,
        cost_engine: ExecutionCostEngine | None = None,
    ) -> None:
        self.ledger = ledger
        self.scheduler = scheduler
        self.identity_resolver = identity_resolver
        self.fill_model = fill_model or NextOpenAssumedFullFill()
        if not self.fill_model.deterministic:
            raise ValueError("OMS requires a deterministic fill model")
        if not self.fill_model.model_id.strip() or not self.fill_model.model_version.strip():
            raise ValueError("OMS fill model identity and version must be nonempty")
        if OrderType.MARKET not in self.fill_model.supported_order_types:
            raise ValueError("OMS fill model must support the market-order baseline")
        self.cost_engine = cost_engine or ExecutionCostEngine.from_scenario(
            ExecutionCostScenario.named(ExecutionCostScenarioName.BASELINE)
        )
        self._orders: dict[str, OrderRecord] = {}
        self._fills: dict[str, SimulatedFillRecord] = {}
        self._transitions: list[OrderTransition] = []
        self._event_digests: dict[str, str] = {}
        self._fill_idempotency = FillIdempotencyLedger()
        self._halted = False
        self._last_reconciliation = None
        self._pending_batch_plans: dict[str, PendingBatchPlan] = {}
        self._batch_event_to_batch: dict[str, str] = {}
        self._batch_results: dict[str, BatchExecutionResult] = {}
        scheduler.event_bus.registry.definition(EventType.SIMULATED_FILL_RECORDED)
        if self.handler_id in scheduler.event_bus._handlers:
            raise ValueError("OMS fill handler is already registered")
        scheduler.event_bus.register_handler(
            HandlerRegistration(
                self.handler_id,
                frozenset({EventType.SIMULATED_FILL_RECORDED}),
                0,
                self._handle_fill_event,
            )
        )
        lifecycle_types = frozenset({
            EventType.ORDER_CANCEL_REQUESTED,
            EventType.ORDER_REPLACE_REQUESTED,
            EventType.ORDER_REPLACED,
            EventType.ORDER_REPLACE_REJECTED,
            EventType.ORDER_EXPIRED,
            EventType.OMS_ORDER_ACKNOWLEDGED,
            EventType.OMS_ORDER_CANCEL_ACKNOWLEDGED,
            EventType.OMS_ORDER_REJECTED,
            EventType.OMS_ORDER_ORPHANED,
            EventType.OMS_ORDER_UNKNOWN,
            EventType.OMS_ORDER_RECONCILED,
        })
        scheduler.event_bus.registry.definition(EventType.OMS_ORDER_ACKNOWLEDGED)
        if self.lifecycle_handler_id in scheduler.event_bus._handlers:
            raise ValueError("OMS lifecycle handler is already registered")
        scheduler.event_bus.register_handler(
            HandlerRegistration(
                self.lifecycle_handler_id,
                lifecycle_types,
                0,
                self._handle_lifecycle_event,
            )
        )
        if self.batch_handler_id in scheduler.event_bus._handlers:
            raise ValueError("OMS buy-batch handler is already registered")
        scheduler.event_bus.register_handler(
            HandlerRegistration(
                self.batch_handler_id,
                frozenset({EventType.OMS_BUY_BATCH_READY}),
                0,
                self._handle_buy_batch_ready,
            )
        )

    @property
    def orders(self) -> tuple[OrderRecord, ...]:
        return tuple(sorted(self._orders.values(), key=lambda item: str(item.intent.order_id)))

    @property
    def fills(self) -> tuple[SimulatedFillRecord, ...]:
        return tuple(sorted(self._fills.values(), key=lambda item: str(item.fill.fill_id)))

    @property
    def transitions(self) -> tuple[OrderTransition, ...]:
        return tuple(self._transitions)

    @property
    def history(self) -> OrderHistory:
        return OrderHistory(self.transitions)

    def execution_report(self, order_id: OrderId | str) -> OrderExecutionReport:
        record = self.get_order(order_id)
        return OrderExecutionReport(
            str(record.intent.order_id),
            record.state,
            record.accepted_quantity,
            record.cumulative_filled_quantity,
            record.leaves_quantity,
            record.average_fill_price,
            record.created_at_ns,
            record.updated_at_ns,
            None if record.rejection_code is None else record.rejection_code.value,
            record.rejection_reason,
            record.intent.requested_quantity,
            Quantity(record.intent.requested_quantity.amount - record.cumulative_filled_quantity.amount),
        )

    def get_order(self, order_id: OrderId | str) -> OrderRecord:
        try:
            return self._orders[str(order_id)]
        except KeyError as exc:
            raise KeyError(f"unknown order: {order_id}") from exc

    def _validate_intent(self, intent: OrderIntent) -> tuple[OrderRejectionCode, str] | None:
        if intent.account_id is not None and intent.account_id != self.ledger.account.account_id:
            return OrderRejectionCode.INVALID_PROPOSAL, "order account differs from active ledger"
        if intent.proposal_id is None or intent.idempotency_key is None:
            return OrderRejectionCode.INVALID_PROPOSAL, "order lacks proposal or idempotency identity"
        if intent.order_type is not OrderType.MARKET:
            return OrderRejectionCode.UNSUPPORTED_ORDER_TYPE, "only simulated market orders are supported"
        if intent.execution_model_id != self.fill_model.model_id:
            return OrderRejectionCode.UNSUPPORTED_ORDER_TYPE, "order execution model differs from fill model"
        if intent.eligible_execution_timestamp_ns is None:
            return OrderRejectionCode.MISSING_OPEN_PRICE, "order has no next-open eligibility timestamp"
        if intent.dataset_revision_id is None:
            return OrderRejectionCode.FUTURE_DATA_VIOLATION, "order lacks a pinned dataset revision"
        if intent.metadata_revision_id is None or intent.quantity_step is None:
            return (
                OrderRejectionCode.UNKNOWN_HISTORICAL_CONSTRAINTS,
                "order lacks time-valid market quantity constraints",
            )
        if intent.decision_reference_price is None or intent.decision_reference_price.amount <= 0:
            return OrderRejectionCode.INVALID_REFERENCE_PRICE, "order decision reference price is invalid"
        try:
            identity = self.identity_resolver(intent.instrument_id)
        except Exception:
            return OrderRejectionCode.INVALID_INSTRUMENT, "canonical instrument identity is unavailable"
        if identity.instrument_id != intent.instrument_id:
            return OrderRejectionCode.INVALID_INSTRUMENT, "resolved instrument identity does not match order"
        if identity.quote_currency != self.ledger.account.account_currency:
            return OrderRejectionCode.INVALID_ACCOUNT_CURRENCY, "instrument quote currency differs from account"
        if intent.requested_quantity.amount <= 0:
            return OrderRejectionCode.INVALID_PROPOSAL, "requested quantity must be positive"
        if intent.requested_quantity.amount % intent.quantity_step.amount != 0:
            return OrderRejectionCode.INVALID_QUANTITY_STEP, "requested quantity is not a valid step multiple"
        if (
            intent.minimum_quantity is not None
            and intent.requested_quantity.amount < intent.minimum_quantity.amount
        ):
            return OrderRejectionCode.BELOW_MINIMUM_QUANTITY, "requested quantity is below the instrument minimum"
        decision_notional = intent.requested_quantity.amount * intent.decision_reference_price.amount
        if intent.minimum_notional is not None and decision_notional < intent.minimum_notional:
            return OrderRejectionCode.BELOW_MINIMUM_NOTIONAL, "requested notional is below the instrument minimum"
        if intent.maximum_quantity is not None and intent.requested_quantity.amount > intent.maximum_quantity.amount:
            return OrderRejectionCode.INVALID_PROPOSAL, "requested quantity exceeds the instrument maximum"
        if intent.maximum_notional is not None and decision_notional > intent.maximum_notional:
            return OrderRejectionCode.INVALID_PROPOSAL, "requested notional exceeds the instrument maximum"
        return None

    def submit(
        self,
        intent: OrderIntent,
        created_at_ns: TimestampNs,
        *,
        client_order_id: str | None = None,
    ) -> OrderRecord:
        """Create a deterministic NEW_PENDING order or a structured rejected record."""
        key = str(intent.order_id)
        existing = self._orders.get(key)
        if existing is not None:
            if existing.intent != intent:
                raise ValueError("internal order ID was reused with different intent content")
            return existing
        digest = sha256(canonical_json_bytes(intent)).hexdigest()
        client_id = digest[:32] if client_order_id is None else client_order_id
        if not client_id.strip():
            raise ValueError("client order ID must be nonempty")
        if any(item.client_order_id == client_id for item in self._orders.values()):
            raise ValueError("client order ID is already in use")
        rejection = self._validate_intent(intent)
        if created_at_ns.value < intent.decision_ts_ns.value:
            rejection = (
                OrderRejectionCode.INVALID_PROPOSAL,
                "order creation timestamp precedes its decision timestamp",
            )
        if (
            intent.eligible_execution_timestamp_ns is not None
            and created_at_ns.value >= intent.eligible_execution_timestamp_ns.value
        ):
            rejection = (
                OrderRejectionCode.EXPIRED_ORDER,
                "order was created at or after its eligible execution boundary",
            )
        if rejection is None:
            for other in self._orders.values():
                if (
                    other.intent.instrument_id == intent.instrument_id
                    and other.intent.eligible_execution_timestamp_ns
                    == intent.eligible_execution_timestamp_ns
                    and other.intent.side is not intent.side
                    and other.state not in TERMINAL_STATES
                ):
                    rejection = (
                        OrderRejectionCode.INVALID_PROPOSAL,
                        "opposite-side orders would self-cross at the same execution boundary",
                    )
                    break
        if rejection is None:
            record = OrderRecord(
                intent,
                client_id,
                None,
                OrderState.NEW_PENDING,
                Quantity(Decimal(0)),
                Quantity(Decimal(0)),
                Quantity(Decimal(0)),
                created_at_ns,
                created_at_ns,
            )
            event_type = LifecycleEvent.CREATED
            reason = "order intent accepted for OMS validation"
        else:
            code, reason = rejection
            record = OrderRecord(
                intent,
                client_id,
                None,
                OrderState.REJECTED,
                Quantity(Decimal(0)),
                Quantity(Decimal(0)),
                Quantity(Decimal(0)),
                created_at_ns,
                created_at_ns,
                rejection_code=code,
                rejection_reason=reason,
            )
            event_type = LifecycleEvent.REJECT
        self._orders[key] = record
        self._append_transition(
            record,
            None,
            event_type,
            record.state,
            created_at_ns,
            Decimal(0),
            Decimal(0),
            Decimal(0),
            Decimal(0),
            reason,
        )
        return record

    def acknowledge(
        self,
        order_id: OrderId | str,
        timestamp_ns: TimestampNs,
        *,
        accepted_quantity: Quantity | None = None,
        event_id: str | None = None,
    ) -> OrderRecord:
        record = self.get_order(order_id)
        if record.state is not OrderState.NEW_PENDING:
            if record.state in (
                OrderState.ACKED, OrderState.PARTIALLY_FILLED, OrderState.CANCEL_PENDING,
                OrderState.REPLACE_PENDING, OrderState.FILLED, OrderState.CANCELED, OrderState.EXPIRED,
            ):
                self._append_transition(
                    record, record.state, LifecycleEvent.VALIDATED, record.state, timestamp_ns,
                    record.cumulative_filled_quantity.amount, record.cumulative_filled_quantity.amount,
                    record.leaves_quantity.amount, record.leaves_quantity.amount,
                    "duplicate or stale order acknowledgment", event_id,
                )
                return record
            raise ValueError("only NEW_PENDING orders can be acknowledged")
        accepted = accepted_quantity or record.intent.requested_quantity
        if accepted.amount <= 0 or accepted.amount > record.intent.requested_quantity.amount:
            raise ValueError("accepted quantity must be positive and no greater than requested")
        step = record.intent.quantity_step
        if step is None or accepted.amount % step.amount != 0:
            raise ValueError("accepted quantity violates the instrument quantity step")
        if record.intent.minimum_quantity is not None and accepted.amount < record.intent.minimum_quantity.amount:
            raise ValueError("accepted quantity is below the instrument minimum quantity")
        reference = record.intent.decision_reference_price
        if reference is None:
            raise ValueError("accepted quantity requires the pinned decision reference price")
        accepted_notional = accepted.amount * reference.amount
        if record.intent.minimum_notional is not None and accepted_notional < record.intent.minimum_notional:
            raise ValueError("accepted quantity is below the instrument minimum notional")
        next_state = OrderStateMachine.transition(record.state, LifecycleEvent.VALIDATED)
        updated = replace(
            record,
            state=next_state,
            accepted_quantity=accepted,
            leaves_quantity=accepted,
            updated_at_ns=timestamp_ns,
        )
        self._commit_order_transition(
            updated, record, LifecycleEvent.VALIDATED, timestamp_ns, "order validated and acknowledged", event_id
        )
        return updated

    def reject(
        self,
        order_id: OrderId | str,
        code: OrderRejectionCode,
        reason: str,
        timestamp_ns: TimestampNs,
        *, event_id: str | None = None,
    ) -> OrderRecord:
        record = self.get_order(order_id)
        if record.state is OrderState.REJECTED:
            if record.rejection_code is code and record.rejection_reason == reason:
                self._append_transition(
                    record, record.state, LifecycleEvent.REJECT, record.state, timestamp_ns,
                    record.cumulative_filled_quantity.amount, record.cumulative_filled_quantity.amount,
                    record.leaves_quantity.amount, record.leaves_quantity.amount,
                    "duplicate order rejection", event_id,
                )
                return record
            raise ValueError("rejected order cannot be assigned a conflicting rejection")
        if record.state is not OrderState.NEW_PENDING:
            raise ValueError("only NEW_PENDING orders can be rejected")
        if not reason.strip():
            raise ValueError("rejection reason must be nonempty")
        updated = replace(
            record,
            state=OrderState.REJECTED,
            rejection_code=code,
            rejection_reason=reason,
            updated_at_ns=timestamp_ns,
        )
        self._commit_order_transition(
            updated, record, LifecycleEvent.REJECT, timestamp_ns, reason, event_id
        )
        return updated

    def request_cancel(
        self, order_id: OrderId | str, timestamp_ns: TimestampNs, *, event_id: str | None = None
    ) -> OrderRecord:
        record = self.get_order(order_id)
        if record.pending_cancel:
            self._append_transition(
                record, record.state, LifecycleEvent.CANCEL_REQUEST, record.state, timestamp_ns,
                record.cumulative_filled_quantity.amount, record.cumulative_filled_quantity.amount,
                record.leaves_quantity.amount, record.leaves_quantity.amount,
                "duplicate cancel request", event_id,
            )
            return record
        next_state = OrderStateMachine.transition(record.state, LifecycleEvent.CANCEL_REQUEST)
        updated = replace(
            record, state=next_state, pending_cancel=True, updated_at_ns=timestamp_ns
        )
        self._commit_order_transition(
            updated, record, LifecycleEvent.CANCEL_REQUEST, timestamp_ns, "cancel requested", event_id
        )
        return updated

    def acknowledge_cancel(
        self, order_id: OrderId | str, timestamp_ns: TimestampNs, *, event_id: str | None = None
    ) -> OrderRecord:
        record = self.get_order(order_id)
        if record.state in (OrderState.FILLED, OrderState.CANCELED):
            self._append_transition(
                record, record.state, LifecycleEvent.CANCEL_ACK, record.state, timestamp_ns,
                record.cumulative_filled_quantity.amount, record.cumulative_filled_quantity.amount,
                record.leaves_quantity.amount, record.leaves_quantity.amount,
                "late cancel acknowledgment after full fill" if record.state is OrderState.FILLED else "duplicate cancel acknowledgment", event_id,
            )
            return record
        if not record.pending_cancel:
            raise ValueError("cancel acknowledgment has no pending cancel request")
        if record.leaves_quantity.amount <= 0:
            raise ValueError("cancel acknowledgment cannot cancel an order with no leaves")
        updated = replace(
            record, state=OrderState.CANCELED, pending_cancel=False, updated_at_ns=timestamp_ns
        )
        self._commit_order_transition(
            updated, record, LifecycleEvent.CANCEL_ACK, timestamp_ns, "remaining leaves canceled", event_id
        )
        return updated

    def request_replace(
        self,
        order_id: OrderId | str,
        new_client_order_id: str,
        requested_leaves_quantity: Quantity,
        timestamp_ns: TimestampNs,
        *,
        event_id: str | None = None,
    ) -> OrderRecord:
        record = self.get_order(order_id)
        if record.pending_replacement is not None:
            pending = record.pending_replacement
            if (
                pending.new_client_order_id == new_client_order_id
                and pending.requested_leaves_quantity == requested_leaves_quantity
            ):
                self._append_transition(
                    record, record.state, LifecycleEvent.REPLACE_REQUEST, record.state, timestamp_ns,
                    record.cumulative_filled_quantity.amount, record.cumulative_filled_quantity.amount,
                    record.leaves_quantity.amount, record.leaves_quantity.amount,
                    "duplicate replacement request", event_id,
                )
                return record
            raise ValueError("a different replacement request is already pending")
        if record.pending_cancel:
            raise ValueError("cannot replace an order while cancellation is pending")
        next_state = OrderStateMachine.transition(record.state, LifecycleEvent.REPLACE_REQUEST)
        if new_client_order_id == record.client_order_id:
            raise ValueError("replacement must use a new client order ID")
        if any(
            other.client_order_id == new_client_order_id
            or (
                other.pending_replacement is not None
                and other.pending_replacement.new_client_order_id == new_client_order_id
            )
            for other in self._orders.values()
            if str(other.intent.order_id) != str(record.intent.order_id)
        ):
            raise ValueError("replacement client order ID is already in use")
        step = record.intent.quantity_step
        if step is None or requested_leaves_quantity.amount % step.amount != 0:
            raise ValueError("replacement quantity violates the accepted quantity step")
        if requested_leaves_quantity.amount > record.leaves_quantity.amount:
            raise ValueError("initial replacement policy permits quantity reductions only")
        if (
            record.intent.minimum_quantity is not None
            and requested_leaves_quantity.amount < record.intent.minimum_quantity.amount
        ):
            raise ValueError("replacement leaves are below the instrument minimum quantity")
        reference_price = record.intent.decision_reference_price
        if reference_price is None:
            raise ValueError("replacement requires the pinned decision reference price")
        replacement_notional = requested_leaves_quantity.amount * reference_price.amount
        if (
            record.intent.minimum_notional is not None
            and replacement_notional < record.intent.minimum_notional
        ):
            raise ValueError("replacement leaves are below the instrument minimum notional")
        sequence = record.replacement_sequence + 1
        pending = PendingReplacement(
            new_client_order_id, sequence, requested_leaves_quantity, timestamp_ns
        )
        updated = replace(
            record,
            state=next_state,
            pending_replacement=pending,
            updated_at_ns=timestamp_ns,
        )
        self._commit_order_transition(
            updated, record, LifecycleEvent.REPLACE_REQUEST, timestamp_ns, "quantity reduction requested", event_id
        )
        return updated

    def acknowledge_replace(
        self,
        order_id: OrderId | str,
        replacement_sequence: int,
        timestamp_ns: TimestampNs,
        *,
        event_id: str | None = None,
    ) -> OrderRecord:
        record = self.get_order(order_id)
        pending = record.pending_replacement
        if pending is None:
            if replacement_sequence <= record.replacement_sequence:
                self._append_transition(
                    record, record.state, LifecycleEvent.REPLACE_ACK, record.state, timestamp_ns,
                    record.cumulative_filled_quantity.amount, record.cumulative_filled_quantity.amount,
                    record.leaves_quantity.amount, record.leaves_quantity.amount,
                    "duplicate or stale replacement acknowledgment", event_id,
                )
                return record
            raise ValueError("replacement acknowledgment has no matching pending request")
        if replacement_sequence < pending.replacement_sequence:
            self._append_transition(
                record, record.state, LifecycleEvent.REPLACE_ACK, record.state, timestamp_ns,
                record.cumulative_filled_quantity.amount, record.cumulative_filled_quantity.amount,
                record.leaves_quantity.amount, record.leaves_quantity.amount,
                "stale replacement acknowledgment ignored", event_id,
            )
            return record
        if replacement_sequence > pending.replacement_sequence:
            raise ValueError("replacement acknowledgment sequence is ahead of pending request")
        new_leaves = min(
            pending.requested_leaves_quantity.amount, record.leaves_quantity.amount
        )
        accepted = record.cumulative_filled_quantity.amount + new_leaves
        replacement_event = (
            LifecycleEvent.REPLACE_ACK
            if record.cumulative_filled_quantity.amount == 0
            else LifecycleEvent.REPLACE_ACK_PARTIAL
        )
        next_state = OrderStateMachine.transition(record.state, replacement_event)
        updated = replace(
            record,
            client_order_id=pending.new_client_order_id,
            original_client_order_id=record.original_client_order_id or record.client_order_id,
            state=next_state,
            accepted_quantity=Quantity(accepted),
            leaves_quantity=Quantity(new_leaves),
            pending_replacement=None,
            replacement_sequence=replacement_sequence,
            updated_at_ns=timestamp_ns,
        )
        self._commit_order_transition(
            updated, record, replacement_event, timestamp_ns,
            "replacement acknowledged with cumulative fills preserved", event_id
        )
        return updated

    def reject_replace(
        self, order_id: OrderId | str, replacement_sequence: int, timestamp_ns: TimestampNs,
        *, event_id: str | None = None
    ) -> OrderRecord:
        record = self.get_order(order_id)
        pending = record.pending_replacement
        if pending is None and record.state is OrderState.FILLED and replacement_sequence <= record.replacement_sequence:
            self._append_transition(
                record, record.state, LifecycleEvent.REPLACE_REJECT, record.state, timestamp_ns,
                record.cumulative_filled_quantity.amount, record.cumulative_filled_quantity.amount,
                Decimal(0), Decimal(0), "late replacement rejection after full fill", event_id,
            )
            return record
        if pending is None and replacement_sequence <= record.replacement_sequence:
            self._append_transition(
                record, record.state, LifecycleEvent.REPLACE_REJECT, record.state, timestamp_ns,
                record.cumulative_filled_quantity.amount, record.cumulative_filled_quantity.amount,
                record.leaves_quantity.amount, record.leaves_quantity.amount,
                "duplicate or stale replacement rejection", event_id,
            )
            return record
        if pending is None or pending.replacement_sequence != replacement_sequence:
            raise ValueError("replacement rejection does not match pending sequence")
        rejection_event = (
            LifecycleEvent.REPLACE_REJECT
            if record.cumulative_filled_quantity.amount == 0
            else LifecycleEvent.REPLACE_REJECT_PARTIAL
        )
        next_state = OrderStateMachine.transition(record.state, rejection_event)
        updated = replace(
            record, state=next_state, pending_replacement=None,
            replacement_sequence=replacement_sequence, updated_at_ns=timestamp_ns
        )
        self._commit_order_transition(
            updated, record, rejection_event, timestamp_ns,
            "replacement rejected; prior leaves retained", event_id
        )
        return updated

    def expire(
        self, order_id: OrderId | str, timestamp_ns: TimestampNs, reason: str,
        *, event_id: str | None = None
    ) -> OrderRecord:
        record = self.get_order(order_id)
        eligible = record.intent.eligible_execution_timestamp_ns
        if eligible is None or timestamp_ns.value < eligible.value:
            raise ValueError("order cannot expire before its eligible execution boundary")
        if record.state is OrderState.EXPIRED:
            self._append_transition(
                record, record.state, LifecycleEvent.EXPIRE, record.state, timestamp_ns,
                record.cumulative_filled_quantity.amount, record.cumulative_filled_quantity.amount,
                record.leaves_quantity.amount, record.leaves_quantity.amount,
                "duplicate expiry observation", event_id,
            )
            return record
        if record.pending_cancel or record.pending_replacement is not None:
            raise ValueError("order with a pending cancel or replace cannot expire")
        if record.state not in (OrderState.ACKED, OrderState.PARTIALLY_FILLED):
            raise ValueError("only active accepted orders can expire")
        updated = replace(
            record, state=OrderState.EXPIRED, updated_at_ns=timestamp_ns,
            pending_cancel=False, pending_replacement=None,
        )
        self._commit_order_transition(
            updated, record, LifecycleEvent.EXPIRE, timestamp_ns, reason, event_id
        )
        return updated

    def mark_orphaned(
        self, order_id: OrderId | str, timestamp_ns: TimestampNs, reason: str,
        *, event_id: str | None = None
    ) -> OrderRecord:
        record = self.get_order(order_id)
        if record.state is OrderState.ORPHANED:
            self._append_transition(
                record, record.state, LifecycleEvent.MARK_ORPHANED, record.state, timestamp_ns,
                record.cumulative_filled_quantity.amount, record.cumulative_filled_quantity.amount,
                record.leaves_quantity.amount, record.leaves_quantity.amount,
                "duplicate orphan observation", event_id,
            )
            return record
        if record.state in TERMINAL_STATES or record.state is OrderState.NEW_PENDING:
            raise ValueError("only accepted nonterminal orders can become orphaned")
        next_state = OrderStateMachine.transition(record.state, LifecycleEvent.MARK_ORPHANED)
        updated = replace(
            record, state=next_state, updated_at_ns=timestamp_ns,
            pending_cancel=False, pending_replacement=None,
        )
        self._commit_order_transition(
            updated, record, LifecycleEvent.MARK_ORPHANED, timestamp_ns, reason, event_id
        )
        return updated

    def mark_unknown(
        self, order_id: OrderId | str, timestamp_ns: TimestampNs, reason: str,
        *, event_id: str | None = None
    ) -> OrderRecord:
        record = self.get_order(order_id)
        if record.state is OrderState.UNKNOWN_RECONCILE:
            self._append_transition(
                record, record.state, LifecycleEvent.MARK_UNKNOWN, record.state, timestamp_ns,
                record.cumulative_filled_quantity.amount, record.cumulative_filled_quantity.amount,
                record.leaves_quantity.amount, record.leaves_quantity.amount,
                "duplicate unknown-state observation", event_id,
            )
            return record
        if record.state in TERMINAL_STATES or record.state is OrderState.NEW_PENDING:
            raise ValueError("only accepted nonterminal orders can become unknown")
        next_state = OrderStateMachine.transition(record.state, LifecycleEvent.MARK_UNKNOWN)
        updated = replace(
            record, state=next_state, updated_at_ns=timestamp_ns,
            pending_cancel=False, pending_replacement=None,
        )
        self._commit_order_transition(
            updated, record, LifecycleEvent.MARK_UNKNOWN, timestamp_ns, reason, event_id
        )
        return updated

    def reconcile_recovery_state(
        self, order_id: OrderId | str, timestamp_ns: TimestampNs, *, accepted: bool,
        event_id: str | None = None
    ) -> OrderRecord:
        record = self.get_order(order_id)
        if record.state not in (OrderState.ORPHANED, OrderState.UNKNOWN_RECONCILE):
            raise ValueError("order is not in a recovery state")
        if not accepted:
            raise ValueError("recovery cannot silently accept an unresolved order")
        recovery_event = (
            LifecycleEvent.RECONCILED_PARTIAL
            if record.cumulative_filled_quantity.amount > 0
            else LifecycleEvent.RECONCILED
        )
        next_state = OrderStateMachine.transition(record.state, recovery_event)
        updated = replace(record, state=next_state, updated_at_ns=timestamp_ns)
        self._commit_order_transition(
            updated, record, recovery_event, timestamp_ns,
            "external simulation state reconciled to accepted order", event_id
        )
        return updated

    def _build_fill_events(
        self,
        record: OrderRecord,
        execution_price: ExecutionPrice,
        *,
        source_priority: int,
        source_sequence: int,
        causation_id: EventId | None = None,
        derived: bool = False,
    ) -> tuple[EventEnvelope, ...]:
        if record.state not in (
            OrderState.ACKED,
            OrderState.PARTIALLY_FILLED,
            OrderState.CANCEL_PENDING,
            OrderState.REPLACE_PENDING,
        ):
            raise ValueError("only accepted nonterminal orders can receive fills")
        context = FillModelContext(record, execution_price)
        if self.fill_model.model_id != record.intent.execution_model_id:
            raise ValueError("fill model identity differs from the accepted order")
        slices = self.fill_model.generate(context)
        total = sum((item.quantity.amount for item in slices), Decimal(0))
        if total > record.leaves_quantity.amount:
            raise ValueError("fill model generated quantity beyond accepted leaves")
        identity = self.identity_resolver(record.intent.instrument_id)
        if identity.instrument_id != record.intent.instrument_id:
            raise ValueError("resolved instrument identity does not match accepted order")
        if identity.quote_currency != self.ledger.account.account_currency:
            raise ValueError("fill instrument currency differs from account currency")
        events: list[EventEnvelope] = []
        for item in slices:
            terms = self.cost_engine.calculate_fill_terms(
                item.quantity, execution_price.price, record.intent.side, identity.quote_currency
            )
            commission = terms.commission.amount
            if not isinstance(commission, Decimal) or not commission.is_finite() or commission < 0:
                raise ValueError("commission model must return a finite nonnegative amount")
            fill_id = FillId(
                sha256(
                    canonical_json_bytes(
                        (
                            str(record.intent.order_id),
                            execution_price.market_data_event_id,
                            execution_price.timestamp_ns.value,
                            str(execution_price.dataset_revision_id),
                            item.ordinal,
                            item.quantity.amount,
                        )
                    )
                ).hexdigest()
            )
            payload = SimulatedFillPayload(
                order_id=str(record.intent.order_id),
                fill_id=str(fill_id),
                idempotency_key=record.intent.idempotency_key or "",
                instrument_id=str(record.intent.instrument_id),
                side=record.intent.side.value,
                fill_quantity=format(item.quantity.amount, "f"),
                fill_price=format(terms.fill_price.amount, "f"),
                reference_price=format(execution_price.price.amount, "f"),
                commission=format(commission, "f"),
                commission_currency=identity.quote_currency.code,
                execution_timestamp_ns=execution_price.timestamp_ns.value,
                market_data_event_id=execution_price.market_data_event_id,
                execution_model_id=self.fill_model.model_id,
                execution_model_version=self.fill_model.model_version,
                dataset_revision_id=str(execution_price.dataset_revision_id),
                liquidity_flag=LiquidityFlag.TAKER.value,
            )
            events.append(
                EventEnvelope(
                    event_id=EventId(sha256(canonical_json_bytes(payload)).hexdigest()),
                    event_type=EventType.SIMULATED_FILL_RECORDED,
                    source_id=SourceId("oms-simulator"),
                    ingest_ts_ns=execution_price.timestamp_ns,
                    schema_version=EVENT_ENVELOPE_SCHEMA_VERSION,
                    payload=payload,
                    source_sequence=source_sequence,
                    source_priority=source_priority,
                    source_record_ordinal=item.ordinal,
                    ingest_sequence=None if derived else 0,
                    available_at_ns=execution_price.timestamp_ns,
                    barrier_ts_ns=execution_price.timestamp_ns,
                    idempotency_key=f"oms-fill:{fill_id}",
                    causation_id=causation_id,
                    correlation_id=EventId(str(record.intent.order_id)),
                    producer_category="oms",
                )
            )
        return tuple(events)

    def schedule_fills(
        self,
        order_id: OrderId | str,
        execution_price: ExecutionPrice,
        *,
        source_priority: int = 0,
        source_sequence: int = 0,
    ) -> tuple[EventEnvelope, ...]:
        """Create immutable fill events at the exact eligible open; caller runs the scheduler."""
        record = self.get_order(order_id)
        events = self._build_fill_events(
            record,
            execution_price,
            source_priority=source_priority,
            source_sequence=source_sequence,
        )
        for event in events:
            self.scheduler.schedule(event)
        return events

    @staticmethod
    def _map_planning_rejection(code: object) -> OrderRejectionCode:
        value = getattr(code, "value", str(code))
        mapping = {
            "INVALID_INSTRUMENT": OrderRejectionCode.INVALID_INSTRUMENT,
            "INACTIVE_INSTRUMENT": OrderRejectionCode.INACTIVE_INSTRUMENT,
            "UNKNOWN_HISTORICAL_CONSTRAINTS": OrderRejectionCode.UNKNOWN_HISTORICAL_CONSTRAINTS,
            "INVALID_QUANTITY_STEP": OrderRejectionCode.INVALID_QUANTITY_STEP,
            "BELOW_MINIMUM_QUANTITY": OrderRejectionCode.BELOW_MINIMUM_QUANTITY,
            "BELOW_MINIMUM_NOTIONAL": OrderRejectionCode.BELOW_MINIMUM_NOTIONAL,
            "ABOVE_MAXIMUM_QUANTITY": OrderRejectionCode.INVALID_PROPOSAL,
            "ABOVE_MAXIMUM_NOTIONAL": OrderRejectionCode.INVALID_PROPOSAL,
            "MISSING_DECISION_PRICE": OrderRejectionCode.INVALID_REFERENCE_PRICE,
            "INSUFFICIENT_CASH": OrderRejectionCode.INSUFFICIENT_CASH,
        }
        return mapping.get(value, OrderRejectionCode.INVALID_PROPOSAL)

    def _finalize_batch(self, batch_id: str) -> BatchExecutionResult:
        plan = self._pending_batch_plans[batch_id]
        if plan.pending_event_ids:
            raise RuntimeError("cannot finalize a batch while execution events remain pending")
        if plan.actual_post_sell_cash is None:
            plan = replace(plan, actual_post_sell_cash=self.ledger.available_cash)
            self._pending_batch_plans[batch_id] = plan
        reconciliation = self._assert_reconciled()
        timestamp = plan.timestamp_ns
        ledger_state = self.ledger.state
        valuation_snapshot = None
        valuation_error = None
        marks: dict[InstrumentId, ValuationMark] = {}
        for instrument_id, execution_price in plan.price_references:
            marks[instrument_id] = ValuationMark(
                execution_price.price,
                timestamp,
                execution_price.market_data_event_id,
            )
        for position in ledger_state.positions:
            if (
                position.quantity > 0
                and position.instrument_id not in marks
                and position.market_price is not None
                and position.valuation_timestamp_ns is not None
            ):
                marks[position.instrument_id] = ValuationMark(
                    position.market_price,
                    TimestampNs(position.valuation_timestamp_ns),
                    "last-known-ledger-mark",
                )
        try:
            valuation_snapshot = build_snapshot(
                self.ledger.account,
                ledger_state,
                timestamp,
                marks,
                (plan.batch.dataset_revision_id,),
                ValuationMode.LAST_KNOWN_INDICATIVE,
            )
        except (ValuationError, ValueError) as exc:
            valuation_error = str(exc)
        post_snapshot = PostExecutionAccountSnapshot(
            str(self.ledger.account.account_id),
            timestamp,
            ledger_state,
            PortfolioLedger.state_digest(ledger_state),
            valuation_snapshot,
            valuation_error,
        )
        reports = tuple(
            self.execution_report(order_id)
            for order_id in sorted(plan.all_order_ids)
        )
        target_deviations = tuple(
            (report.order_id, report.target_deviation_quantity)
            for report in reports
            if report.target_deviation_quantity is not None
        )
        batch_event_ids = {str(item.event_id) for item in plan.events}
        processed_events = tuple(
            step.event for step in plan.scheduler_steps
            if str(step.event.event_id) in batch_event_ids
        )
        result = BatchExecutionResult(
            batch_id,
            timestamp,
            processed_events,
            plan.scheduler_steps,
            reports,
            plan.accepted_buy_quantities,
            target_deviations,
            plan.batch.post_sell_available_cash,
            plan.actual_post_sell_cash,
            post_snapshot,
            reconciliation,
        )
        self._batch_results[batch_id] = result
        self._pending_batch_plans.pop(batch_id, None)
        for event_id, mapped_batch in tuple(self._batch_event_to_batch.items()):
            if mapped_batch == batch_id:
                self._batch_event_to_batch.pop(event_id, None)
        return result

    @property
    def batch_results(self) -> tuple[BatchExecutionResult, ...]:
        return tuple(self._batch_results[key] for key in sorted(self._batch_results))

    def schedule_batch(self, batch: ExecutionBatch) -> BatchExecutionResult:
        """Execute sells, then size and execute buys, through one deterministic Stage 4 barrier."""
        if not isinstance(batch, ExecutionBatch):
            raise TypeError("OMS batch execution requires an ExecutionBatch")
        if batch.batch_id in self._batch_results:
            return self._batch_results[batch.batch_id]
        if str(self.ledger.account.account_id) != batch.account_id:
            raise ValueError("execution batch account does not match OMS ledger account")
        if batch.execution_timestamp_ns <= batch.decision_timestamp_ns:
            raise ValueError("batch execution boundary must follow its decision boundary")
        current_clock_time = self.scheduler.clock.current_time_ns
        if current_clock_time is not None and current_clock_time.value > batch.execution_timestamp_ns:
            raise ValueError("batch execution boundary precedes the scheduler clock")
        timestamp = TimestampNs(batch.execution_timestamp_ns)
        decision_timestamp = TimestampNs(batch.decision_timestamp_ns)
        references = dict(batch.execution_price_references)
        if len(references) != len(batch.execution_price_references):
            raise ValueError("execution batch contains duplicate price references")

        eligible_intents = tuple(batch.eligible_sell_intents) + tuple(batch.scaled_buy_intents)
        for intent in eligible_intents:
            price = references.get(intent.instrument_id)
            if price is None:
                raise ValueError("execution batch is missing a required open-price reference")
            if price.timestamp_ns.value != timestamp.value:
                raise ValueError("execution price reference is not at the exact batch boundary")
            if price.dataset_revision_id != intent.dataset_revision_id or str(price.dataset_revision_id) != batch.dataset_revision_id:
                raise ValueError("execution batch price revision differs from order provenance")
            if intent.execution_model_id != self.fill_model.model_id:
                raise ValueError("execution batch order references a different fill model")

        # Repeated calls resume an existing pending batch rather than duplicating orders/events.
        plan = self._pending_batch_plans.get(batch.batch_id)
        if plan is None:
            all_intents = tuple(batch.ordered_sell_intents) + tuple(batch.original_buy_intents)
            all_order_ids = tuple(sorted({str(item.order_id) for item in all_intents}))
            sell_intents_by_instrument = {
                str(item.instrument_id): item for item in batch.ordered_sell_intents
            }
            buy_intents_by_instrument = {
                str(item.instrument_id): item for item in batch.original_buy_intents
            }

            # Record planner rejections as immutable rejected OMS orders.
            for rejection in batch.sell_rejections:
                intent = sell_intents_by_instrument.get(str(rejection.instrument_id))
                if intent is None:
                    raise ValueError("sell planning rejection has no matching original intent")
                record = self.submit(intent, decision_timestamp)
                if record.state is OrderState.NEW_PENDING:
                    self.reject(
                        record.intent.order_id,
                        self._map_planning_rejection(rejection.code),
                        rejection.reason,
                        decision_timestamp,
                        event_id=f"{batch.batch_id}:sell-rejection:{record.intent.order_id}",
                    )
            rejected_buy_ids: set[str] = set()
            for rejection in batch.buy_rejections:
                intent = buy_intents_by_instrument.get(str(rejection.instrument_id))
                if intent is None:
                    raise ValueError("buy planning rejection has no matching original intent")
                record = self.submit(intent, decision_timestamp)
                rejected_buy_ids.add(str(record.intent.order_id))
                if record.state is OrderState.NEW_PENDING:
                    self.reject(
                        record.intent.order_id,
                        self._map_planning_rejection(rejection.code),
                        rejection.reason,
                        decision_timestamp,
                        event_id=f"{batch.batch_id}:buy-rejection:{record.intent.order_id}",
                    )

            sell_order_ids: list[str] = []
            sell_events: list[EventEnvelope] = []
            sells = tuple(sorted(
                batch.eligible_sell_intents,
                key=lambda item: (str(item.instrument_id), str(item.order_id)),
            ))
            for index, intent in enumerate(sells):
                record = self.submit(intent, decision_timestamp)
                if record.state is not OrderState.NEW_PENDING:
                    continue
                self.acknowledge(record.intent.order_id, decision_timestamp)
                sell_order_ids.append(str(record.intent.order_id))
                sell_events.extend(
                    self.schedule_fills(
                        record.intent.order_id,
                        references[record.intent.instrument_id],
                        source_priority=0,
                        source_sequence=index,
                    )
                )

            original_buys = {str(item.order_id): item for item in batch.original_buy_intents}
            buy_order_ids: list[str] = []
            initial_accepted: dict[str, Quantity] = {
                order_id: Quantity(Decimal(0)) for order_id in rejected_buy_ids
            }
            initial_deviations: dict[str, Quantity] = {
                order_id: self.get_order(order_id).intent.requested_quantity
                for order_id in rejected_buy_ids
            }
            buys = tuple(sorted(
                batch.scaled_buy_intents,
                key=lambda item: (str(item.instrument_id), str(item.order_id)),
            ))
            for candidate in buys:
                original = original_buys.get(str(candidate.order_id))
                if original is None:
                    raise ValueError("scaled buy intent has no matching original target intent")
                record = self.submit(original, decision_timestamp)
                if record.state is not OrderState.NEW_PENDING:
                    initial_accepted[str(record.intent.order_id)] = Quantity(Decimal(0))
                    initial_deviations[str(record.intent.order_id)] = record.intent.requested_quantity
                    continue
                buy_order_ids.append(str(record.intent.order_id))

            ready_event = None
            initial_events = list(sell_events)
            pending_event_ids = [str(item.event_id) for item in sell_events]
            if sell_order_ids or buy_order_ids:
                ready_event = self._build_buy_batch_ready_event(batch.batch_id, timestamp)
                self.scheduler.schedule(ready_event)
                initial_events.append(ready_event)
                pending_event_ids.append(str(ready_event.event_id))

            plan = PendingBatchPlan(
                batch=batch,
                timestamp_ns=timestamp,
                sell_order_ids=tuple(sell_order_ids),
                buy_order_ids=tuple(buy_order_ids),
                all_order_ids=all_order_ids,
                price_references=tuple(sorted(references.items(), key=lambda item: str(item[0]))),
                pending_event_ids=tuple(sorted(set(pending_event_ids))),
                events=tuple(initial_events),
                accepted_buy_quantities=tuple(sorted(initial_accepted.items())),
                target_deviations=tuple(sorted(initial_deviations.items())),
                actual_post_sell_cash=self.ledger.available_cash if ready_event is None else None,
            )
            self._pending_batch_plans[batch.batch_id] = plan
            for event_id in plan.pending_event_ids:
                self._batch_event_to_batch[event_id] = batch.batch_id

        while self._pending_batch_plans[batch.batch_id].pending_event_ids:
            step = self.process_next(through=timestamp)
            if step is None:
                raise RuntimeError("Stage 4 scheduler drained before the execution batch completed")

        return self._finalize_batch(batch.batch_id)
