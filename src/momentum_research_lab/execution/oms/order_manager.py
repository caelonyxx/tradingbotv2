"""Deterministic OMS coordinator with scheduler-gated fill application."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace
from decimal import ROUND_DOWN, Decimal, localcontext
from hashlib import sha256
from typing import TYPE_CHECKING

from momentum_research_lab.domain.enums import EventType, LiquidityFlag, OrderSide, OrderType
from momentum_research_lab.domain.events import EVENT_ENVELOPE_SCHEMA_VERSION, EventEnvelope
from momentum_research_lab.domain.identifiers import (
    EventId,
    FillId,
    InstrumentId,
    OrderId,
    SourceId,
)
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
from momentum_research_lab.execution.costs.cost_models import (
    ExecutionCostEngine,
    ExecutionCostScenario,
    ExecutionCostScenarioName,
)
from momentum_research_lab.execution.execution_batches import ExecutionBatch
from momentum_research_lab.execution.oms.batch import (
    BatchCashSnapshot,
    BatchExecutionResult,
    BuyAffordabilityDecision,
    PendingBatchPlan,
    PostExecutionAccountSnapshot,
)
from momentum_research_lab.execution.oms.execution_reports import OrderExecutionReport
from momentum_research_lab.execution.oms.fill_models import (
    FillModel,
    FillModelContext,
    NextOpenAssumedFullFill,
)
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
from momentum_research_lab.execution.oms.state_machine import TERMINAL_STATES, OrderStateMachine
from momentum_research_lab.execution.prices import ExecutionPrice
from momentum_research_lab.infrastructure.serialization import canonical_json_bytes
from momentum_research_lab.portfolio.errors import ValuationError
from momentum_research_lab.portfolio.ledger import PortfolioLedger
from momentum_research_lab.portfolio.positions import PositionState
from momentum_research_lab.portfolio.snapshots import build_snapshot
from momentum_research_lab.portfolio.valuation import ValuationMark, ValuationMode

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
        self._initial_positions = tuple(self.ledger.state.positions)
        self._initial_applied_fill_ids = tuple(
            sorted(fill_id for fill_id, _ in self.ledger.state.applied_fills)
        )
        self._fills: dict[str, SimulatedFillRecord] = {}
        self._transitions: list[OrderTransition] = []
        self._event_digests: dict[str, str] = {}
        self._fill_idempotency = FillIdempotencyLedger()
        self._halted = False
        self._last_reconciliation: OmsReconciliation | None = None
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
        lifecycle_types = frozenset(
            {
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
            }
        )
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
            Quantity(
                record.intent.requested_quantity.amount - record.cumulative_filled_quantity.amount
            ),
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
            return (
                OrderRejectionCode.INVALID_PROPOSAL,
                "order lacks proposal or idempotency identity",
            )
        if intent.order_type is not OrderType.MARKET:
            return (
                OrderRejectionCode.UNSUPPORTED_ORDER_TYPE,
                "only simulated market orders are supported",
            )
        if intent.execution_model_id != self.fill_model.model_id:
            return (
                OrderRejectionCode.UNSUPPORTED_ORDER_TYPE,
                "order execution model differs from fill model",
            )
        if intent.eligible_execution_timestamp_ns is None:
            return (
                OrderRejectionCode.MISSING_OPEN_PRICE,
                "order has no next-open eligibility timestamp",
            )
        if (
            intent.eligible_execution_timestamp_ns == intent.decision_ts_ns
            and not intent.same_timestamp_phase_ordered
        ):
            return (
                OrderRejectionCode.INVALID_PROPOSAL,
                "same-timestamp order lacks phase-order authorization",
            )
        if intent.dataset_revision_id is None:
            return OrderRejectionCode.FUTURE_DATA_VIOLATION, "order lacks a pinned dataset revision"
        if intent.metadata_revision_id is None or intent.quantity_step is None:
            return (
                OrderRejectionCode.UNKNOWN_HISTORICAL_CONSTRAINTS,
                "order lacks time-valid market quantity constraints",
            )
        if intent.decision_reference_price is None or intent.decision_reference_price.amount <= 0:
            return (
                OrderRejectionCode.INVALID_REFERENCE_PRICE,
                "order decision reference price is invalid",
            )
        try:
            identity = self.identity_resolver(intent.instrument_id)
        except Exception:
            return (
                OrderRejectionCode.INVALID_INSTRUMENT,
                "canonical instrument identity is unavailable",
            )
        if identity.instrument_id != intent.instrument_id:
            return (
                OrderRejectionCode.INVALID_INSTRUMENT,
                "resolved instrument identity does not match order",
            )
        if identity.quote_currency != self.ledger.account.account_currency:
            return (
                OrderRejectionCode.INVALID_ACCOUNT_CURRENCY,
                "instrument quote currency differs from account",
            )
        if intent.requested_quantity.amount <= 0:
            return OrderRejectionCode.INVALID_PROPOSAL, "requested quantity must be positive"
        if intent.requested_quantity.amount % intent.quantity_step.amount != 0:
            return (
                OrderRejectionCode.INVALID_QUANTITY_STEP,
                "requested quantity is not a valid step multiple",
            )
        if (
            intent.minimum_quantity is not None
            and intent.requested_quantity.amount < intent.minimum_quantity.amount
        ):
            return (
                OrderRejectionCode.BELOW_MINIMUM_QUANTITY,
                "requested quantity is below the instrument minimum",
            )
        decision_notional = (
            intent.requested_quantity.amount * intent.decision_reference_price.amount
        )
        if intent.minimum_notional is not None and decision_notional < intent.minimum_notional:
            return (
                OrderRejectionCode.BELOW_MINIMUM_NOTIONAL,
                "requested notional is below the instrument minimum",
            )
        if (
            intent.maximum_quantity is not None
            and intent.requested_quantity.amount > intent.maximum_quantity.amount
        ):
            return (
                OrderRejectionCode.INVALID_PROPOSAL,
                "requested quantity exceeds the instrument maximum",
            )
        if intent.maximum_notional is not None and decision_notional > intent.maximum_notional:
            return (
                OrderRejectionCode.INVALID_PROPOSAL,
                "requested notional exceeds the instrument maximum",
            )
        return None

    def submit(
        self,
        intent: OrderIntent,
        created_at_ns: TimestampNs,
        *,
        client_order_id: str | None = None,
        allow_same_timestamp_execution: bool = False,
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
        if not isinstance(allow_same_timestamp_execution, bool):
            raise TypeError("allow_same_timestamp_execution must be boolean")
        if allow_same_timestamp_execution and not (
            intent.same_timestamp_phase_ordered
            and created_at_ns == intent.decision_ts_ns
            and created_at_ns == intent.eligible_execution_timestamp_ns
        ):
            raise ValueError(
                "same-timestamp authorization requires creation, decision and execution equality"
            )
        rejection = self._validate_intent(intent)
        if created_at_ns.value < intent.decision_ts_ns.value:
            rejection = (
                OrderRejectionCode.INVALID_PROPOSAL,
                "order creation timestamp precedes its decision timestamp",
            )
        if (
            intent.eligible_execution_timestamp_ns is not None
            and (
                created_at_ns.value > intent.eligible_execution_timestamp_ns.value
                or (
                    created_at_ns.value == intent.eligible_execution_timestamp_ns.value
                    and not allow_same_timestamp_execution
                )
            )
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
                OrderState.ACKED,
                OrderState.PARTIALLY_FILLED,
                OrderState.CANCEL_PENDING,
                OrderState.REPLACE_PENDING,
                OrderState.FILLED,
                OrderState.CANCELED,
                OrderState.EXPIRED,
            ):
                self._append_transition(
                    record,
                    record.state,
                    LifecycleEvent.VALIDATED,
                    record.state,
                    timestamp_ns,
                    record.cumulative_filled_quantity.amount,
                    record.cumulative_filled_quantity.amount,
                    record.leaves_quantity.amount,
                    record.leaves_quantity.amount,
                    "duplicate or stale order acknowledgment",
                    event_id,
                )
                return record
            raise ValueError("only NEW_PENDING orders can be acknowledged")
        accepted = accepted_quantity or record.intent.requested_quantity
        if accepted.amount <= 0 or accepted.amount > record.intent.requested_quantity.amount:
            raise ValueError("accepted quantity must be positive and no greater than requested")
        step = record.intent.quantity_step
        if step is None or accepted.amount % step.amount != 0:
            raise ValueError("accepted quantity violates the instrument quantity step")
        if (
            record.intent.minimum_quantity is not None
            and accepted.amount < record.intent.minimum_quantity.amount
        ):
            raise ValueError("accepted quantity is below the instrument minimum quantity")
        reference = record.intent.decision_reference_price
        if reference is None:
            raise ValueError("accepted quantity requires the pinned decision reference price")
        accepted_notional = accepted.amount * reference.amount
        if (
            record.intent.minimum_notional is not None
            and accepted_notional < record.intent.minimum_notional
        ):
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
            updated,
            record,
            LifecycleEvent.VALIDATED,
            timestamp_ns,
            "order validated and acknowledged",
            event_id,
        )
        return updated

    def reject(
        self,
        order_id: OrderId | str,
        code: OrderRejectionCode,
        reason: str,
        timestamp_ns: TimestampNs,
        *,
        event_id: str | None = None,
    ) -> OrderRecord:
        record = self.get_order(order_id)
        if record.state is OrderState.REJECTED:
            if record.rejection_code is code and record.rejection_reason == reason:
                self._append_transition(
                    record,
                    record.state,
                    LifecycleEvent.REJECT,
                    record.state,
                    timestamp_ns,
                    record.cumulative_filled_quantity.amount,
                    record.cumulative_filled_quantity.amount,
                    record.leaves_quantity.amount,
                    record.leaves_quantity.amount,
                    "duplicate order rejection",
                    event_id,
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
                record,
                record.state,
                LifecycleEvent.CANCEL_REQUEST,
                record.state,
                timestamp_ns,
                record.cumulative_filled_quantity.amount,
                record.cumulative_filled_quantity.amount,
                record.leaves_quantity.amount,
                record.leaves_quantity.amount,
                "duplicate cancel request",
                event_id,
            )
            return record
        next_state = OrderStateMachine.transition(record.state, LifecycleEvent.CANCEL_REQUEST)
        updated = replace(record, state=next_state, pending_cancel=True, updated_at_ns=timestamp_ns)
        self._commit_order_transition(
            updated,
            record,
            LifecycleEvent.CANCEL_REQUEST,
            timestamp_ns,
            "cancel requested",
            event_id,
        )
        return updated

    def acknowledge_cancel(
        self, order_id: OrderId | str, timestamp_ns: TimestampNs, *, event_id: str | None = None
    ) -> OrderRecord:
        record = self.get_order(order_id)
        if record.state in (OrderState.FILLED, OrderState.CANCELED):
            self._append_transition(
                record,
                record.state,
                LifecycleEvent.CANCEL_ACK,
                record.state,
                timestamp_ns,
                record.cumulative_filled_quantity.amount,
                record.cumulative_filled_quantity.amount,
                record.leaves_quantity.amount,
                record.leaves_quantity.amount,
                "late cancel acknowledgment after full fill"
                if record.state is OrderState.FILLED
                else "duplicate cancel acknowledgment",
                event_id,
            )
            return record
        if not record.pending_cancel:
            raise ValueError("cancel acknowledgment has no pending cancel request")
        if record.leaves_quantity.amount <= 0:
            raise ValueError("cancel acknowledgment cannot cancel an order with no leaves")
        updated = replace(
            record,
            state=OrderState.CANCELED,
            accepted_quantity=record.cumulative_filled_quantity,
            leaves_quantity=Quantity(Decimal(0)),
            pending_cancel=False,
            updated_at_ns=timestamp_ns,
        )
        self._commit_order_transition(
            updated,
            record,
            LifecycleEvent.CANCEL_ACK,
            timestamp_ns,
            "remaining leaves canceled",
            event_id,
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
                    record,
                    record.state,
                    LifecycleEvent.REPLACE_REQUEST,
                    record.state,
                    timestamp_ns,
                    record.cumulative_filled_quantity.amount,
                    record.cumulative_filled_quantity.amount,
                    record.leaves_quantity.amount,
                    record.leaves_quantity.amount,
                    "duplicate replacement request",
                    event_id,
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
            updated,
            record,
            LifecycleEvent.REPLACE_REQUEST,
            timestamp_ns,
            "quantity reduction requested",
            event_id,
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
                    record,
                    record.state,
                    LifecycleEvent.REPLACE_ACK,
                    record.state,
                    timestamp_ns,
                    record.cumulative_filled_quantity.amount,
                    record.cumulative_filled_quantity.amount,
                    record.leaves_quantity.amount,
                    record.leaves_quantity.amount,
                    "duplicate or stale replacement acknowledgment",
                    event_id,
                )
                return record
            raise ValueError("replacement acknowledgment has no matching pending request")
        if replacement_sequence < pending.replacement_sequence:
            self._append_transition(
                record,
                record.state,
                LifecycleEvent.REPLACE_ACK,
                record.state,
                timestamp_ns,
                record.cumulative_filled_quantity.amount,
                record.cumulative_filled_quantity.amount,
                record.leaves_quantity.amount,
                record.leaves_quantity.amount,
                "stale replacement acknowledgment ignored",
                event_id,
            )
            return record
        if replacement_sequence > pending.replacement_sequence:
            raise ValueError("replacement acknowledgment sequence is ahead of pending request")
        new_leaves = min(pending.requested_leaves_quantity.amount, record.leaves_quantity.amount)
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
            updated,
            record,
            replacement_event,
            timestamp_ns,
            "replacement acknowledged with cumulative fills preserved",
            event_id,
        )
        return updated

    def reject_replace(
        self,
        order_id: OrderId | str,
        replacement_sequence: int,
        timestamp_ns: TimestampNs,
        *,
        event_id: str | None = None,
    ) -> OrderRecord:
        record = self.get_order(order_id)
        pending = record.pending_replacement
        if (
            pending is None
            and record.state is OrderState.FILLED
            and replacement_sequence <= record.replacement_sequence
        ):
            self._append_transition(
                record,
                record.state,
                LifecycleEvent.REPLACE_REJECT,
                record.state,
                timestamp_ns,
                record.cumulative_filled_quantity.amount,
                record.cumulative_filled_quantity.amount,
                Decimal(0),
                Decimal(0),
                "late replacement rejection after full fill",
                event_id,
            )
            return record
        if pending is None and replacement_sequence <= record.replacement_sequence:
            self._append_transition(
                record,
                record.state,
                LifecycleEvent.REPLACE_REJECT,
                record.state,
                timestamp_ns,
                record.cumulative_filled_quantity.amount,
                record.cumulative_filled_quantity.amount,
                record.leaves_quantity.amount,
                record.leaves_quantity.amount,
                "duplicate or stale replacement rejection",
                event_id,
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
            record,
            state=next_state,
            pending_replacement=None,
            replacement_sequence=replacement_sequence,
            updated_at_ns=timestamp_ns,
        )
        self._commit_order_transition(
            updated,
            record,
            rejection_event,
            timestamp_ns,
            "replacement rejected; prior leaves retained",
            event_id,
        )
        return updated

    def expire(
        self,
        order_id: OrderId | str,
        timestamp_ns: TimestampNs,
        reason: str,
        *,
        event_id: str | None = None,
    ) -> OrderRecord:
        record = self.get_order(order_id)
        eligible = record.intent.eligible_execution_timestamp_ns
        if eligible is None or timestamp_ns.value < eligible.value:
            raise ValueError("order cannot expire before its eligible execution boundary")
        if record.state is OrderState.EXPIRED:
            if record.leaves_quantity.amount > 0:
                repaired = replace(
                    record,
                    accepted_quantity=record.cumulative_filled_quantity,
                    leaves_quantity=Quantity(Decimal(0)),
                    updated_at_ns=timestamp_ns,
                )
                self._commit_order_transition(
                    repaired,
                    record,
                    LifecycleEvent.EXPIRE,
                    timestamp_ns,
                    "repaired stale expired leaves quantity",
                    event_id,
                )
                return repaired
            self._append_transition(
                record,
                record.state,
                LifecycleEvent.EXPIRE,
                record.state,
                timestamp_ns,
                record.cumulative_filled_quantity.amount,
                record.cumulative_filled_quantity.amount,
                record.leaves_quantity.amount,
                record.leaves_quantity.amount,
                "duplicate expiry observation",
                event_id,
            )
            return record
        if record.pending_cancel or record.pending_replacement is not None:
            raise ValueError("order with a pending cancel or replace cannot expire")
        if record.state not in (OrderState.ACKED, OrderState.PARTIALLY_FILLED):
            raise ValueError("only active accepted orders can expire")
        updated = replace(
            record,
            state=OrderState.EXPIRED,
            accepted_quantity=record.cumulative_filled_quantity,
            leaves_quantity=Quantity(Decimal(0)),
            updated_at_ns=timestamp_ns,
            pending_cancel=False,
            pending_replacement=None,
        )
        self._commit_order_transition(
            updated, record, LifecycleEvent.EXPIRE, timestamp_ns, reason, event_id
        )
        return updated

    def mark_orphaned(
        self,
        order_id: OrderId | str,
        timestamp_ns: TimestampNs,
        reason: str,
        *,
        event_id: str | None = None,
    ) -> OrderRecord:
        record = self.get_order(order_id)
        if record.state is OrderState.ORPHANED:
            self._append_transition(
                record,
                record.state,
                LifecycleEvent.MARK_ORPHANED,
                record.state,
                timestamp_ns,
                record.cumulative_filled_quantity.amount,
                record.cumulative_filled_quantity.amount,
                record.leaves_quantity.amount,
                record.leaves_quantity.amount,
                "duplicate orphan observation",
                event_id,
            )
            return record
        if record.state in TERMINAL_STATES or record.state is OrderState.NEW_PENDING:
            raise ValueError("only accepted nonterminal orders can become orphaned")
        next_state = OrderStateMachine.transition(record.state, LifecycleEvent.MARK_ORPHANED)
        updated = replace(
            record,
            state=next_state,
            updated_at_ns=timestamp_ns,
            pending_cancel=False,
            pending_replacement=None,
        )
        self._commit_order_transition(
            updated, record, LifecycleEvent.MARK_ORPHANED, timestamp_ns, reason, event_id
        )
        return updated

    def mark_unknown(
        self,
        order_id: OrderId | str,
        timestamp_ns: TimestampNs,
        reason: str,
        *,
        event_id: str | None = None,
    ) -> OrderRecord:
        record = self.get_order(order_id)
        if record.state is OrderState.UNKNOWN_RECONCILE:
            self._append_transition(
                record,
                record.state,
                LifecycleEvent.MARK_UNKNOWN,
                record.state,
                timestamp_ns,
                record.cumulative_filled_quantity.amount,
                record.cumulative_filled_quantity.amount,
                record.leaves_quantity.amount,
                record.leaves_quantity.amount,
                "duplicate unknown-state observation",
                event_id,
            )
            return record
        if record.state in TERMINAL_STATES or record.state is OrderState.NEW_PENDING:
            raise ValueError("only accepted nonterminal orders can become unknown")
        next_state = OrderStateMachine.transition(record.state, LifecycleEvent.MARK_UNKNOWN)
        updated = replace(
            record,
            state=next_state,
            updated_at_ns=timestamp_ns,
            pending_cancel=False,
            pending_replacement=None,
        )
        self._commit_order_transition(
            updated, record, LifecycleEvent.MARK_UNKNOWN, timestamp_ns, reason, event_id
        )
        return updated

    def reconcile_recovery_state(
        self,
        order_id: OrderId | str,
        timestamp_ns: TimestampNs,
        *,
        accepted: bool,
        event_id: str | None = None,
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
            updated,
            record,
            recovery_event,
            timestamp_ns,
            "external simulation state reconciled to accepted order",
            event_id,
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
        correlation_id: EventId | None = None,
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
                    correlation_id=correlation_id or EventId(str(record.intent.order_id)),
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
        actual_post_sell_cash = plan.actual_post_sell_cash
        assert actual_post_sell_cash is not None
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
                position.quantity != 0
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
                mode=ValuationMode.LAST_KNOWN_INDICATIVE,
                dataset_revision_references=(plan.batch.dataset_revision_id,),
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
        reports = tuple(self.execution_report(order_id) for order_id in sorted(plan.all_order_ids))
        target_deviations = tuple(
            (report.order_id, report.target_deviation_quantity)
            for report in reports
            if report.target_deviation_quantity is not None
        )
        batch_event_ids = {str(item.event_id) for item in plan.events}
        processed_events = tuple(
            step.event
            for step in plan.scheduler_steps
            if str(step.event.event_id) in batch_event_ids
        )
        result = BatchExecutionResult(
            batch_id,
            timestamp,
            plan.batch.dataset_revision_id,
            plan.batch.execution_config_hash,
            processed_events,
            plan.scheduler_steps,
            reports,
            plan.accepted_buy_quantities,
            target_deviations,
            plan.batch.post_sell_available_cash,
            actual_post_sell_cash,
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
        if batch.execution_timestamp_ns < batch.decision_timestamp_ns:
            raise ValueError("batch execution boundary cannot precede its decision boundary")
        if (
            batch.execution_timestamp_ns == batch.decision_timestamp_ns
        ) != batch.same_timestamp_phase_ordered:
            raise ValueError("same-timestamp batch requires explicit phase-order authorization")
        current_clock_time = self.scheduler.clock.current_time_ns
        if (
            current_clock_time is not None
            and batch.decision_timestamp_ns < current_clock_time.value
        ):
            raise ValueError("batch decision boundary precedes the scheduler clock")
        if (
            current_clock_time is not None
            and current_clock_time.value > batch.execution_timestamp_ns
        ):
            raise ValueError("batch execution boundary precedes the scheduler clock")
        timestamp = TimestampNs(batch.execution_timestamp_ns)
        decision_timestamp = TimestampNs(batch.decision_timestamp_ns)
        references = dict(batch.execution_price_references)
        if len(references) != len(batch.execution_price_references):
            raise ValueError("execution batch contains duplicate price references")

        all_intents = tuple(batch.ordered_sell_intents) + tuple(batch.original_buy_intents)
        if any(
            item.same_timestamp_phase_ordered != batch.same_timestamp_phase_ordered
            for item in all_intents
        ):
            raise ValueError("execution batch and order intent phase-order markers differ")
        order_keys = tuple(item.idempotency_key for item in all_intents)
        if any(key is None for key in order_keys) or len(order_keys) != len(set(order_keys)):
            raise ValueError("execution batch requires unique nonempty order idempotency keys")

        hard_buy_rejection_codes = {
            "INVALID_INSTRUMENT",
            "INACTIVE_INSTRUMENT",
            "UNKNOWN_HISTORICAL_CONSTRAINTS",
            "MISSING_DECISION_PRICE",
        }
        buy_rejections_by_instrument = {
            str(item.instrument_id): item for item in batch.buy_rejections
        }
        reprocessable_buys = tuple(
            item
            for item in batch.original_buy_intents
            if (
                str(item.instrument_id) not in buy_rejections_by_instrument
                or getattr(buy_rejections_by_instrument[str(item.instrument_id)].code, "value", "")
                not in hard_buy_rejection_codes
            )
        )
        eligible_intents = tuple(batch.eligible_sell_intents) + reprocessable_buys
        for intent in eligible_intents:
            price = references.get(intent.instrument_id)
            if price is None:
                raise ValueError("execution batch is missing a required open-price reference")
            if price.timestamp_ns.value != timestamp.value:
                raise ValueError("execution price reference is not at the exact batch boundary")
            if (
                price.dataset_revision_id != intent.dataset_revision_id
                or str(price.dataset_revision_id) != batch.dataset_revision_id
            ):
                raise ValueError("execution batch price revision differs from order provenance")
            if intent.execution_model_id != self.fill_model.model_id:
                raise ValueError("execution batch order references a different fill model")

        # Repeated calls resume an existing pending batch rather than duplicating orders/events.
        plan = self._pending_batch_plans.get(batch.batch_id)
        if plan is not None and plan.batch != batch:
            raise ValueError("pending batch ID was reused with conflicting execution content")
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
                rejection_intent = sell_intents_by_instrument.get(str(rejection.instrument_id))
                if rejection_intent is None:
                    raise ValueError("sell planning rejection has no matching original intent")
                record = self.submit(
                    rejection_intent,
                    decision_timestamp,
                    allow_same_timestamp_execution=batch.same_timestamp_phase_ordered,
                )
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
                if getattr(rejection.code, "value", "") not in hard_buy_rejection_codes:
                    continue
                rejection_intent = buy_intents_by_instrument.get(str(rejection.instrument_id))
                if rejection_intent is None:
                    raise ValueError("buy planning rejection has no matching original intent")
                record = self.submit(
                    rejection_intent,
                    decision_timestamp,
                    allow_same_timestamp_execution=batch.same_timestamp_phase_ordered,
                )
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
            sells = tuple(
                sorted(
                    batch.eligible_sell_intents,
                    key=lambda item: (str(item.instrument_id), str(item.order_id)),
                )
            )
            for index, intent in enumerate(sells):
                record = self.submit(
                    intent,
                    decision_timestamp,
                    allow_same_timestamp_execution=batch.same_timestamp_phase_ordered,
                )
                if record.state is not OrderState.NEW_PENDING:
                    continue
                self.acknowledge(record.intent.order_id, decision_timestamp)
                sell_order_ids.append(str(record.intent.order_id))
                sell_events.extend(
                    self.schedule_fills(
                        record.intent.order_id,
                        references[record.intent.instrument_id],
                        source_priority=1,
                        source_sequence=index,
                    )
                )

            buy_order_ids: list[str] = []
            initial_accepted: dict[str, Quantity] = {
                order_id: Quantity(Decimal(0)) for order_id in rejected_buy_ids
            }
            initial_deviations: dict[str, Quantity] = {
                order_id: self.get_order(order_id).intent.requested_quantity
                for order_id in rejected_buy_ids
            }
            buys = tuple(
                sorted(
                    reprocessable_buys,
                    key=lambda item: (str(item.instrument_id), str(item.order_id)),
                )
            )
            for original in buys:
                record = self.submit(
                    original,
                    decision_timestamp,
                    allow_same_timestamp_execution=batch.same_timestamp_phase_ordered,
                )
                if record.state is not OrderState.NEW_PENDING:
                    initial_accepted[str(record.intent.order_id)] = Quantity(Decimal(0))
                    initial_deviations[str(record.intent.order_id)] = (
                        record.intent.requested_quantity
                    )
                    continue
                price = references.get(record.intent.instrument_id)
                if price is None:
                    self.reject(
                        record.intent.order_id,
                        OrderRejectionCode.INVALID_REFERENCE_PRICE,
                        "no eligible execution open exists for the buy intent",
                        decision_timestamp,
                        event_id=f"{batch.batch_id}:buy-missing-open:{record.intent.order_id}",
                    )
                    initial_accepted[str(record.intent.order_id)] = Quantity(Decimal(0))
                    initial_deviations[str(record.intent.order_id)] = (
                        record.intent.requested_quantity
                    )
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

    def schedule_lifecycle_event(
        self,
        event_type: EventType,
        payload: OrderLifecyclePayload,
        timestamp_ns: TimestampNs,
    ) -> EventEnvelope:
        """Schedule an idempotent lifecycle command through the Stage 4 event bus."""
        supported = {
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
        }
        if event_type not in supported:
            raise ValueError("unsupported OMS lifecycle event type")
        if not isinstance(payload, OrderLifecyclePayload):
            raise TypeError("OMS lifecycle event requires OrderLifecyclePayload")
        digest = sha256(
            canonical_json_bytes((event_type.value, payload, timestamp_ns.value))
        ).hexdigest()
        event_id = EventId(f"evt-{digest}")
        correlation = EventId(f"order-{sha256(payload.order_id.encode()).hexdigest()}")
        event = EventEnvelope(
            event_id=event_id,
            event_type=event_type,
            source_id=SourceId("oms-lifecycle"),
            ingest_ts_ns=timestamp_ns,
            schema_version=EVENT_ENVELOPE_SCHEMA_VERSION,
            payload=payload,
            source_sequence=payload.replacement_sequence or 0,
            source_priority=1,
            source_record_ordinal=int(digest[:15], 16),
            ingest_sequence=0,
            available_at_ns=timestamp_ns,
            barrier_ts_ns=timestamp_ns,
            idempotency_key=payload.idempotency_key,
            correlation_id=correlation,
            producer_category="oms",
        )
        self.scheduler.schedule(event)
        return event

    def _build_lifecycle_event(
        self,
        event_type: EventType,
        payload: OrderLifecyclePayload,
        timestamp_ns: TimestampNs,
        *,
        source_priority: int,
        source_sequence: int,
        causation_id: EventId,
        correlation_id: EventId | None = None,
    ) -> EventEnvelope:
        digest = sha256(
            canonical_json_bytes((event_type.value, payload, timestamp_ns.value, str(causation_id)))
        ).hexdigest()
        return EventEnvelope(
            event_id=EventId(f"evt-{digest}"),
            event_type=event_type,
            source_id=SourceId("oms-batch-lifecycle"),
            ingest_ts_ns=timestamp_ns,
            schema_version=EVENT_ENVELOPE_SCHEMA_VERSION,
            payload=payload,
            source_sequence=source_sequence,
            source_priority=source_priority,
            source_record_ordinal=int(digest[:15], 16),
            ingest_sequence=None,
            available_at_ns=timestamp_ns,
            barrier_ts_ns=timestamp_ns,
            idempotency_key=payload.idempotency_key,
            causation_id=causation_id,
            correlation_id=correlation_id or EventId(payload.order_id),
            producer_category="oms",
        )

    def _build_buy_batch_ready_event(
        self, batch_id: str, timestamp_ns: TimestampNs
    ) -> EventEnvelope:
        payload = OrderBatchReadyPayload(batch_id, f"oms-buy-batch:{batch_id}", timestamp_ns.value)
        digest = sha256(canonical_json_bytes(payload)).hexdigest()
        return EventEnvelope(
            event_id=EventId(f"evt-{digest}"),
            event_type=EventType.OMS_BUY_BATCH_READY,
            source_id=SourceId("oms-buy-batch"),
            ingest_ts_ns=timestamp_ns,
            schema_version=EVENT_ENVELOPE_SCHEMA_VERSION,
            payload=payload,
            source_sequence=0,
            source_priority=2,
            source_record_ordinal=int(digest[:15], 16),
            ingest_sequence=0,
            available_at_ns=timestamp_ns,
            barrier_ts_ns=timestamp_ns,
            idempotency_key=payload.idempotency_key,
            correlation_id=EventId(f"batch-{batch_id}"),
            producer_category="oms",
        )

    def _handle_buy_batch_ready(self, event: EventEnvelope) -> HandlerResult:
        payload = event.payload
        if not isinstance(payload, OrderBatchReadyPayload):
            raise TypeError("buy-batch event payload is invalid")
        plan = self._pending_batch_plans.get(payload.batch_id)
        if plan is None:
            raise ValueError("buy-batch event references an unknown batch")
        timestamp = event.barrier_ts_ns
        if timestamp is None or timestamp.value != plan.timestamp_ns.value:
            raise ValueError("buy-batch event timestamp differs from its execution boundary")
        if payload.execution_timestamp_ns != timestamp.value:
            raise ValueError("buy-batch payload timestamp differs from its event boundary")
        if payload.idempotency_key != f"oms-buy-batch:{payload.batch_id}":
            raise ValueError("buy-batch idempotency key differs from batch identity")

        transitions: list[StateTransitionProposal] = [
            StateTransitionProposal(
                f"{payload.batch_id}:post-sell-cash",
                "RECORD_POST_SELL_CASH",
                BatchCashSnapshot(payload.batch_id, self.ledger.available_cash),
            )
        ]
        derived_events: list[EventEnvelope] = []
        references = dict(plan.price_references)

        # Sells are already committed because their fill events have source priority 0.
        for index, order_id in enumerate(plan.sell_order_ids):
            record = self.get_order(order_id)
            if (
                record.state in (OrderState.ACKED, OrderState.PARTIALLY_FILLED)
                and record.leaves_quantity.amount > 0
            ):
                expiry_payload = OrderLifecyclePayload(
                    order_id,
                    f"batch-expire:{payload.batch_id}:sell:{order_id}",
                    reason="unfilled eligible sell quantity expired at the execution boundary",
                )
                derived_events.append(
                    self._build_lifecycle_event(
                        EventType.ORDER_EXPIRED,
                        expiry_payload,
                        timestamp,
                        source_priority=4,
                        source_sequence=index,
                        causation_id=event.event_id,
                        correlation_id=event.correlation_id or event.event_id,
                    )
                )

        buy_candidates: list[
            tuple[str, OrderRecord, Decimal, ExecutionPrice, InstrumentIdentity]
        ] = []
        total_required = Decimal(0)
        for order_id in plan.buy_order_ids:
            record = self.get_order(order_id)
            price = references[record.intent.instrument_id]
            if price.timestamp_ns.value != timestamp.value:
                raise ValueError("buy execution price is not from the exact eligible open")
            if price.dataset_revision_id != record.intent.dataset_revision_id:
                raise ValueError("buy execution price dataset revision differs from its order")
            if record.intent.execution_model_id != self.fill_model.model_id:
                raise ValueError("buy order execution model differs from configured fill model")
            identity = self.identity_resolver(record.intent.instrument_id)
            if identity.instrument_id != record.intent.instrument_id:
                raise ValueError("resolved buy instrument identity is not canonical")
            if identity.quote_currency != self.ledger.account.account_currency:
                raise ValueError("buy quote currency differs from account currency")
            step = record.intent.quantity_step
            if step is None:
                raise ValueError("buy order lacks historical quantity-step constraints")
            # Recompute from the original target; Stage 6.2's planned scaling is only provisional.
            candidate_quantity = record.intent.requested_quantity.amount
            terms = self.cost_engine.calculate_fill_terms(
                Quantity(candidate_quantity), price.price, OrderSide.BUY, identity.quote_currency
            )
            commission_amount = terms.commission.amount
            if commission_amount is None:
                raise ValueError("buy affordability estimate is missing commission")
            required = terms.fill_price.amount * candidate_quantity + commission_amount
            if not required.is_finite() or required <= 0:
                raise ValueError("buy affordability estimate is invalid")
            total_required += required
            buy_candidates.append((order_id, record, candidate_quantity, price, identity))

        available_cash = self.ledger.available_cash.amount
        scaling_factor = (
            Decimal(1)
            if total_required <= available_cash
            else (available_cash / total_required if total_required > 0 else Decimal(0))
        )
        accepted: dict[str, Decimal] = {}
        rejection: dict[str, tuple[OrderRejectionCode, str]] = {}
        for order_id, record, candidate_quantity, price, _identity in buy_candidates:
            step = record.intent.quantity_step
            assert step is not None
            units = (candidate_quantity * scaling_factor / step.amount).to_integral_value(
                rounding=ROUND_DOWN
            )
            quantity = units * step.amount
            if quantity <= 0:
                rejection[order_id] = (
                    OrderRejectionCode.INSUFFICIENT_CASH,
                    "post-sell available cash cannot fund the minimum executable quantity",
                )
                continue
            if (
                record.intent.minimum_quantity is not None
                and quantity < record.intent.minimum_quantity.amount
            ):
                rejection[order_id] = (
                    OrderRejectionCode.BELOW_MINIMUM_QUANTITY,
                    "post-sell affordability scaling falls below minimum quantity",
                )
                continue
            notional = quantity * price.price.amount
            decision_price = record.intent.decision_reference_price
            if decision_price is None:
                rejection[order_id] = (
                    OrderRejectionCode.INVALID_REFERENCE_PRICE,
                    "buy order has no pinned decision reference price",
                )
                continue
            if record.intent.minimum_notional is not None and (
                notional < record.intent.minimum_notional
                or quantity * decision_price.amount < record.intent.minimum_notional
            ):
                rejection[order_id] = (
                    OrderRejectionCode.BELOW_MINIMUM_NOTIONAL,
                    "post-sell affordability scaling falls below minimum notional",
                )
                continue
            accepted[order_id] = quantity

        def total_accepted_cost() -> Decimal:
            total = Decimal(0)
            for order_id, quantity in accepted.items():
                record = self.get_order(order_id)
                price = references[record.intent.instrument_id]
                identity = self.identity_resolver(record.intent.instrument_id)
                terms = self.cost_engine.calculate_fill_terms(
                    Quantity(quantity), price.price, OrderSide.BUY, identity.quote_currency
                )
                commission_amount = terms.commission.amount
                if commission_amount is None:
                    raise ValueError("buy affordability estimate is missing commission")
                total += terms.fill_price.amount * quantity + commission_amount
            return total

        # Decimal fee rounding can add a few atoms after proportional flooring.
        while accepted and total_accepted_cost() > available_cash:
            reduced = False
            for order_id in reversed(tuple(accepted)):
                record = self.get_order(order_id)
                step = record.intent.quantity_step
                assert step is not None
                next_quantity = accepted[order_id] - step.amount
                if next_quantity <= 0:
                    del accepted[order_id]
                    rejection[order_id] = (
                        OrderRejectionCode.INSUFFICIENT_CASH,
                        "post-sell cash is insufficient after quantity-step rounding",
                    )
                elif (
                    record.intent.minimum_quantity is not None
                    and next_quantity < record.intent.minimum_quantity.amount
                ):
                    del accepted[order_id]
                    rejection[order_id] = (
                        OrderRejectionCode.BELOW_MINIMUM_QUANTITY,
                        "affordable quantity falls below the instrument minimum",
                    )
                elif record.intent.minimum_notional is not None and (
                    next_quantity * references[record.intent.instrument_id].price.amount
                    < record.intent.minimum_notional
                    or (
                        record.intent.decision_reference_price is not None
                        and next_quantity * record.intent.decision_reference_price.amount
                        < record.intent.minimum_notional
                    )
                ):
                    del accepted[order_id]
                    rejection[order_id] = (
                        OrderRejectionCode.BELOW_MINIMUM_NOTIONAL,
                        "affordable quantity falls below the instrument minimum notional",
                    )
                else:
                    accepted[order_id] = next_quantity
                reduced = True
                break
            if not reduced:
                raise RuntimeError("buy affordability rounding could not satisfy cash constraint")

        for index, (order_id, record, _, price, _) in enumerate(buy_candidates):
            if order_id in rejection:
                code, reason = rejection[order_id]
                decision = BuyAffordabilityDecision(
                    order_id,
                    timestamp,
                    None,
                    code,
                    reason,
                    f"{payload.batch_id}:buy-decision:{order_id}",
                )
                transitions.append(
                    StateTransitionProposal(
                        decision.transition_id, "APPLY_BUY_AFFORDABILITY", decision
                    )
                )
                continue
            quantity = accepted[order_id]
            decision = BuyAffordabilityDecision(
                order_id,
                timestamp,
                Quantity(quantity),
                None,
                None,
                f"{payload.batch_id}:buy-decision:{order_id}",
            )
            transitions.append(
                StateTransitionProposal(decision.transition_id, "APPLY_BUY_AFFORDABILITY", decision)
            )
            simulated_record = replace(
                record,
                state=OrderState.ACKED,
                accepted_quantity=Quantity(quantity),
                leaves_quantity=Quantity(quantity),
                updated_at_ns=timestamp,
            )
            fills = self._build_fill_events(
                simulated_record,
                price,
                source_priority=3,
                source_sequence=index,
                causation_id=event.event_id,
                correlation_id=event.correlation_id or event.event_id,
                derived=True,
            )
            derived_events.extend(fills)
            fill_quantities: list[Decimal] = []
            for item in fills:
                if not isinstance(item.payload, SimulatedFillPayload):
                    raise TypeError("derived OMS fill event has an invalid payload")
                fill_quantities.append(Decimal(item.payload.fill_quantity))
            filled_quantity = sum(fill_quantities, Decimal(0))
            if filled_quantity < quantity:
                expiry_payload = OrderLifecyclePayload(
                    order_id,
                    f"batch-expire:{payload.batch_id}:buy:{order_id}",
                    reason="unfilled eligible buy quantity expired at the execution boundary",
                )
                derived_events.append(
                    self._build_lifecycle_event(
                        EventType.ORDER_EXPIRED,
                        expiry_payload,
                        timestamp,
                        source_priority=4,
                        source_sequence=index,
                        causation_id=event.event_id,
                        correlation_id=event.correlation_id or event.event_id,
                    )
                )

        return HandlerResult(
            self.batch_handler_id,
            transitions=tuple(transitions),
            derived_events=tuple(derived_events),
        )

    def _handle_lifecycle_event(self, event: EventEnvelope) -> HandlerResult:
        if not isinstance(event.payload, OrderLifecyclePayload):
            raise TypeError("OMS lifecycle event payload is invalid")
        transition_id = str(event.event_id)
        return HandlerResult(
            self.lifecycle_handler_id,
            transitions=(
                StateTransitionProposal(
                    transition_id,
                    "APPLY_ORDER_LIFECYCLE",
                    event,
                ),
            ),
        )

    def _apply_lifecycle_event(self, event: EventEnvelope) -> None:
        payload = event.payload
        if not isinstance(payload, OrderLifecyclePayload):
            raise TypeError("OMS lifecycle event payload is invalid")
        timestamp = event.barrier_ts_ns
        if timestamp is None:
            raise ValueError("OMS lifecycle event requires a barrier timestamp")
        event_id = str(event.event_id)
        if event.event_type is EventType.OMS_ORDER_ACKNOWLEDGED:
            accepted = (
                None
                if payload.accepted_quantity is None
                else Quantity(Decimal(payload.accepted_quantity))
            )
            self.acknowledge(
                payload.order_id, timestamp, accepted_quantity=accepted, event_id=event_id
            )
            return
        if event.event_type is EventType.ORDER_CANCEL_REQUESTED:
            self.request_cancel(payload.order_id, timestamp, event_id=event_id)
            return
        if event.event_type is EventType.OMS_ORDER_CANCEL_ACKNOWLEDGED:
            self.acknowledge_cancel(payload.order_id, timestamp, event_id=event_id)
            return
        if event.event_type is EventType.ORDER_REPLACE_REQUESTED:
            if payload.client_order_id is None or payload.requested_leaves_quantity is None:
                raise ValueError("replace request requires client ID and leaves quantity")
            self.request_replace(
                payload.order_id,
                payload.client_order_id,
                Quantity(Decimal(payload.requested_leaves_quantity)),
                timestamp,
                event_id=event_id,
            )
            return
        if event.event_type is EventType.ORDER_REPLACED:
            if payload.replacement_sequence is None:
                raise ValueError("replace acknowledgment requires replacement sequence")
            self.acknowledge_replace(
                payload.order_id, payload.replacement_sequence, timestamp, event_id=event_id
            )
            return
        if event.event_type is EventType.ORDER_REPLACE_REJECTED:
            if payload.replacement_sequence is None:
                raise ValueError("replace rejection requires replacement sequence")
            self.reject_replace(
                payload.order_id, payload.replacement_sequence, timestamp, event_id=event_id
            )
            return
        if event.event_type is EventType.ORDER_EXPIRED:
            self.expire(
                payload.order_id,
                timestamp,
                payload.reason or "eligible open unavailable",
                event_id=event_id,
            )
            return
        if event.event_type is EventType.OMS_ORDER_REJECTED:
            if payload.rejection_code is None or payload.reason is None:
                raise ValueError("order rejection requires structured code and reason")
            self.reject(
                payload.order_id,
                OrderRejectionCode(payload.rejection_code),
                payload.reason,
                timestamp,
                event_id=event_id,
            )
            return
        if event.event_type is EventType.OMS_ORDER_ORPHANED:
            self.mark_orphaned(
                payload.order_id,
                timestamp,
                payload.reason or "orphaned during recovery",
                event_id=event_id,
            )
            return
        if event.event_type is EventType.OMS_ORDER_UNKNOWN:
            self.mark_unknown(
                payload.order_id,
                timestamp,
                payload.reason or "unknown during recovery",
                event_id=event_id,
            )
            return
        if event.event_type is EventType.OMS_ORDER_RECONCILED:
            self.reconcile_recovery_state(
                payload.order_id, timestamp, accepted=True, event_id=event_id
            )
            return
        raise ValueError("unsupported OMS lifecycle event")

    def _handle_fill_event(self, event: EventEnvelope) -> HandlerResult:
        if event.event_type is not EventType.SIMULATED_FILL_RECORDED:
            raise ValueError("OMS fill handler received an unsupported event")
        if not isinstance(event.payload, SimulatedFillPayload):
            raise TypeError("OMS fill event has an invalid payload")
        return HandlerResult(
            self.handler_id,
            (StateTransitionProposal(str(event.event_id), "APPLY_SIMULATED_FILL", event),),
        )

    def commit_dispatch(self, dispatch: DispatchResult) -> None:
        """Commit OMS transitions only after the Stage 4 scheduler prepared the event."""
        derived_events: list[EventEnvelope] = []
        for result in dispatch.handler_results:
            for proposal in result.transitions:
                if proposal.transition_type == "APPLY_SIMULATED_FILL":
                    if not isinstance(proposal.payload, EventEnvelope):
                        raise TypeError("OMS fill transition does not contain its source event")
                    self._apply_fill_event(proposal.payload)
                elif proposal.transition_type == "APPLY_ORDER_LIFECYCLE":
                    if not isinstance(proposal.payload, EventEnvelope):
                        raise TypeError(
                            "OMS lifecycle transition does not contain its source event"
                        )
                    self._apply_lifecycle_event(proposal.payload)
                elif proposal.transition_type == "RECORD_POST_SELL_CASH":
                    if not isinstance(proposal.payload, BatchCashSnapshot):
                        raise TypeError("post-sell cash transition payload is invalid")
                    self._record_post_sell_cash(proposal.payload)
                elif proposal.transition_type == "APPLY_BUY_AFFORDABILITY":
                    if not isinstance(proposal.payload, BuyAffordabilityDecision):
                        raise TypeError("buy affordability transition payload is invalid")
                    self._apply_buy_affordability(proposal.payload)
            derived_events.extend(getattr(result, "derived_events", ()))
        self._commit_batch_dispatch(dispatch, tuple(derived_events))

    def _record_post_sell_cash(self, snapshot: BatchCashSnapshot) -> None:
        plan = self._pending_batch_plans.get(snapshot.batch_id)
        if plan is None:
            raise ValueError("post-sell cash snapshot references an unknown batch")
        self._pending_batch_plans[snapshot.batch_id] = replace(
            plan, actual_post_sell_cash=snapshot.available_cash
        )

    def _apply_buy_affordability(self, decision: BuyAffordabilityDecision) -> None:
        if decision.accepted_quantity is None:
            if decision.rejection_code is None or decision.reason is None:
                raise ValueError("rejected buy decision is missing its structured reason")
            self.reject(
                decision.order_id,
                decision.rejection_code,
                decision.reason,
                decision.timestamp_ns,
                event_id=decision.transition_id,
            )
            accepted = Quantity(Decimal(0))
        else:
            self.acknowledge(
                decision.order_id,
                decision.timestamp_ns,
                accepted_quantity=decision.accepted_quantity,
                event_id=decision.transition_id,
            )
            accepted = decision.accepted_quantity
        for batch_id, plan in tuple(self._pending_batch_plans.items()):
            if decision.order_id in plan.buy_order_ids:
                accepted_map = dict(plan.accepted_buy_quantities)
                accepted_map[decision.order_id] = accepted
                intent = self.get_order(decision.order_id).intent
                deviation_map = dict(plan.target_deviations)
                deviation_map[decision.order_id] = Quantity(
                    intent.requested_quantity.amount - accepted.amount
                )
                self._pending_batch_plans[batch_id] = replace(
                    plan,
                    accepted_buy_quantities=tuple(sorted(accepted_map.items())),
                    target_deviations=tuple(sorted(deviation_map.items())),
                )
                break

    def _commit_batch_dispatch(
        self, dispatch: DispatchResult, derived_events: tuple[EventEnvelope, ...]
    ) -> None:
        dispatch_event_id = getattr(dispatch, "event_id", None)
        if dispatch_event_id is None:
            return
        current_event_id = str(dispatch_event_id)
        batch_id = self._batch_event_to_batch.get(current_event_id)
        if batch_id is None:
            return
        plan = self._pending_batch_plans[batch_id]
        pending = set(plan.pending_event_ids)
        pending.discard(current_event_id)
        events = list(plan.events)
        for event in derived_events:
            event_id = str(event.event_id)
            if event_id not in pending:
                pending.add(event_id)
                events.append(event)
                self._batch_event_to_batch[event_id] = batch_id
        self._pending_batch_plans[batch_id] = replace(
            plan,
            pending_event_ids=tuple(sorted(pending)),
            events=tuple(events),
        )

    def _record_batch_step(self, step: SchedulerStep) -> None:
        event_id = str(step.event.event_id)
        batch_id = self._batch_event_to_batch.pop(event_id, None)
        if batch_id is None:
            return
        plan = self._pending_batch_plans[batch_id]
        pending = set(plan.pending_event_ids)
        pending.discard(event_id)
        already_recorded = any(
            str(item.event.event_id) == event_id for item in plan.scheduler_steps
        )
        steps = plan.scheduler_steps if already_recorded else plan.scheduler_steps + (step,)
        self._pending_batch_plans[batch_id] = replace(
            plan,
            pending_event_ids=tuple(sorted(pending)),
            scheduler_steps=steps,
        )

    def process_next(self, *, through: TimestampNs | None = None) -> SchedulerStep | None:
        """Process the next queued event using the Stage 4 transactional coordinator."""
        if self._halted:
            raise RuntimeError("OMS is halted after a reconciliation failure")
        step = self.scheduler.process_next(self.commit_dispatch, through=through)
        if step is not None:
            self._record_batch_step(step)
        return step

    @property
    def initial_applied_fill_ids(self) -> tuple[str, ...]:
        return self._initial_applied_fill_ids

    @property
    def initial_positions(self) -> tuple[PositionState, ...]:
        return self._initial_positions

    @property
    def halted(self) -> bool:
        return self._halted

    @property
    def last_reconciliation(self) -> OmsReconciliation | None:
        return self._last_reconciliation

    def _assert_reconciled(self) -> OmsReconciliation:
        from momentum_research_lab.execution.oms.reconciliation import reconcile_oms

        report = reconcile_oms(self, self.ledger)
        self._last_reconciliation = report
        if not report.reconciled:
            self._halted = True
            raise RuntimeError("OMS-to-ledger reconciliation failed; execution is halted")
        return report

    def _apply_fill_event(self, event: EventEnvelope) -> None:
        payload = event.payload
        if not isinstance(payload, SimulatedFillPayload):
            raise TypeError("simulated fill event payload is invalid")
        record = self.get_order(payload.order_id)
        quantity = Quantity(Decimal(payload.fill_quantity))
        fill_price = Price(Decimal(payload.fill_price))
        reference_price = Price(Decimal(payload.reference_price))
        fee = Decimal(payload.commission)
        timestamp = TimestampNs(payload.execution_timestamp_ns)
        fill_id = FillId(payload.fill_id)
        fill = Fill(
            fill_id,
            OrderId(payload.order_id),
            InstrumentId(payload.instrument_id),
            OrderSide(payload.side),
            quantity,
            fill_price,
            fee,
            Currency(payload.commission_currency),
            timestamp,
            LiquidityFlag(payload.liquidity_flag),
        )
        fill_digest = sha256(canonical_json_bytes(fill)).hexdigest()
        prior_record = self._fills.get(str(fill_id))
        if prior_record is not None:
            if (
                prior_record.fill != fill
                or prior_record.idempotency_key != payload.idempotency_key
                or prior_record.reference_price != reference_price
                or prior_record.market_data_event_id != payload.market_data_event_id
                or prior_record.execution_model_id != payload.execution_model_id
                or prior_record.execution_model_version != payload.execution_model_version
                or prior_record.dataset_revision_id != payload.dataset_revision_id
            ):
                raise ValueError("fill ID was reused with conflicting content or provenance")
            self._assert_reconciled()
            return
        if timestamp.value < record.updated_at_ns.value:
            raise ValueError(
                "fill event is older than current order state; "
                "process lifecycle events chronologically"
            )
        if record.state not in (
            OrderState.ACKED,
            OrderState.PARTIALLY_FILLED,
            OrderState.CANCEL_PENDING,
            OrderState.REPLACE_PENDING,
        ):
            raise ValueError("terminal or recovery-state order cannot receive a fill")
        if payload.idempotency_key != record.intent.idempotency_key:
            raise ValueError("fill idempotency key differs from accepted order")
        if payload.instrument_id != str(record.intent.instrument_id):
            raise ValueError("fill instrument differs from accepted order")
        if payload.side != record.intent.side.value:
            raise ValueError("fill side differs from accepted order")
        eligible = record.intent.eligible_execution_timestamp_ns
        if eligible is None or timestamp != eligible:
            raise ValueError("fill timestamp differs from exact eligible next-open boundary")
        if record.intent.dataset_revision_id is None or (
            payload.dataset_revision_id != str(record.intent.dataset_revision_id)
        ):
            raise ValueError("fill dataset revision differs from accepted order")
        if (
            payload.execution_model_id != self.fill_model.model_id
            or payload.execution_model_version != self.fill_model.model_version
        ):
            raise ValueError("fill execution model identity differs from accepted order")
        if quantity.amount > record.leaves_quantity.amount:
            raise ValueError("fill quantity exceeds accepted order leaves")
        if timestamp.value != event.ingest_ts_ns.value:
            raise ValueError("fill execution and event ingestion timestamps must match")
        if event.barrier_ts_ns is None or event.barrier_ts_ns != timestamp:
            raise ValueError("fill event must be ordered at its exact execution timestamp")
        identity = self.identity_resolver(record.intent.instrument_id)
        if identity.instrument_id != record.intent.instrument_id:
            raise ValueError("fill instrument identity is not canonical")
        if identity.quote_currency != self.ledger.account.account_currency:
            raise ValueError("fill instrument currency differs from account")
        if fill.fee_currency != identity.quote_currency:
            raise ValueError("fill commission currency differs from instrument quote currency")
        terms = self.cost_engine.calculate_fill_terms(
            quantity, reference_price, record.intent.side, identity.quote_currency
        )
        if terms.fill_price != fill_price or terms.commission.amount != fee:
            raise ValueError("fill price or commission differs from deterministic cost model")
        step = record.intent.quantity_step
        if step is None or quantity.amount % step.amount != 0:
            self._reject_execution(
                record,
                OrderRejectionCode.INVALID_QUANTITY_STEP,
                "fill quantity violates the accepted instrument quantity step",
                timestamp,
            )
            return
        if (
            record.intent.minimum_quantity is not None
            and quantity.amount < record.intent.minimum_quantity.amount
        ):
            self._reject_execution(
                record,
                OrderRejectionCode.BELOW_MINIMUM_QUANTITY,
                "fill quantity is below the instrument minimum",
                timestamp,
            )
            return
        notional = quantity.amount * fill_price.amount
        if record.intent.minimum_notional is not None and notional < record.intent.minimum_notional:
            self._reject_execution(
                record,
                OrderRejectionCode.BELOW_MINIMUM_NOTIONAL,
                "fill notional is below the instrument minimum",
                timestamp,
            )
            return
        if record.intent.side is OrderSide.BUY:
            if notional + fee > self.ledger.available_cash.amount:
                self._reject_execution(
                    record,
                    OrderRejectionCode.INSUFFICIENT_CASH,
                    "purchase fill including commission exceeds available cash",
                    timestamp,
                )
                return
        else:
            position = self.ledger.position(record.intent.instrument_id)
            if position is None or quantity.amount > position.quantity:
                self._reject_execution(
                    record,
                    OrderRejectionCode.INSUFFICIENT_INVENTORY,
                    "sale fill exceeds available ledger inventory",
                    timestamp,
                )
                return
        report = build_execution_cost_report(
            order_id=record.intent.order_id,
            fill_id=fill_id,
            instrument_id=record.intent.instrument_id,
            side=record.intent.side,
            fill_quantity=quantity,
            decision_reference_price=record.intent.decision_reference_price or reference_price,
            terms=terms,
        )
        fill_record = SimulatedFillRecord(
            fill,
            payload.idempotency_key,
            reference_price,
            payload.market_data_event_id,
            payload.execution_model_id,
            payload.execution_model_version,
            payload.dataset_revision_id,
            report,
        )
        with localcontext() as ctx:
            ctx.prec = 34
            cumulative = record.cumulative_filled_quantity.amount + quantity.amount
            leaves = record.leaves_quantity.amount - quantity.amount
            if leaves < 0:
                raise ValueError("fill would create negative leaves quantity")
            total_value = (
                record.average_fill_price.amount if record.average_fill_price else Decimal(0)
            ) * record.cumulative_filled_quantity.amount + fill_price.amount * quantity.amount
            average = total_value / cumulative
        full = leaves == 0
        next_state = (
            OrderState.FILLED
            if full
            else OrderState.REPLACE_PENDING
            if record.pending_replacement is not None
            else OrderState.PARTIALLY_FILLED
        )
        pending_cancel = record.pending_cancel and not full
        pending_replacement = record.pending_replacement if not full else None
        replacement_sequence = (
            record.pending_replacement.replacement_sequence
            if full and record.pending_replacement is not None
            else record.replacement_sequence
        )
        updated = replace(
            record,
            state=next_state,
            cumulative_filled_quantity=Quantity(cumulative),
            leaves_quantity=Quantity(leaves),
            fill_ids=record.fill_ids + (str(fill_id),),
            average_fill_price=Price(average),
            updated_at_ns=timestamp,
            pending_cancel=pending_cancel,
            pending_replacement=pending_replacement,
            replacement_sequence=replacement_sequence,
        )
        # If a prior crash committed the ledger but not OMS state, verify and finish the OMS commit.
        applied = dict(self.ledger.state.applied_fills).get(str(fill_id))
        if applied is None:
            self.ledger.apply_fill(
                fill,
                identity,
                source_reference="stage-6.4-simulated-fill",
                event_id=str(event.event_id),
            )
        elif applied != fill_digest:
            raise ValueError("ledger contains conflicting content for this fill ID")
        self._fill_idempotency.register(fill)
        self._orders[str(record.intent.order_id)] = updated
        self._fills[str(fill_id)] = fill_record
        lifecycle = LifecycleEvent.FULL_FILL if full else LifecycleEvent.PARTIAL_FILL
        self._append_transition(
            updated,
            record.state,
            lifecycle,
            next_state,
            timestamp,
            record.cumulative_filled_quantity.amount,
            cumulative,
            record.leaves_quantity.amount,
            leaves,
            "simulated fill applied exactly once through Stage 4 scheduler",
            event_id=str(event.event_id),
        )
        self._assert_reconciled()

    def _reject_execution(
        self,
        record: OrderRecord,
        code: OrderRejectionCode,
        reason: str,
        timestamp_ns: TimestampNs,
    ) -> None:
        """Reject an unfilled order or cancel only its remaining quantity after partial fills."""
        if record.cumulative_filled_quantity.amount == 0:
            next_state = OrderStateMachine.transition(record.state, LifecycleEvent.EXECUTION_REJECT)
            updated = replace(
                record,
                state=next_state,
                accepted_quantity=Quantity(Decimal(0)),
                leaves_quantity=Quantity(Decimal(0)),
                updated_at_ns=timestamp_ns,
                pending_cancel=False,
                pending_replacement=None,
                rejection_code=code,
                rejection_reason=reason,
            )
        else:
            next_state = OrderStateMachine.transition(record.state, LifecycleEvent.EXECUTION_REJECT)
            updated = replace(
                record,
                state=next_state,
                accepted_quantity=record.cumulative_filled_quantity,
                leaves_quantity=Quantity(Decimal(0)),
                updated_at_ns=timestamp_ns,
                pending_cancel=False,
                pending_replacement=None,
                rejection_code=code,
                rejection_reason=reason,
            )
        self._commit_order_transition(
            updated, record, LifecycleEvent.EXECUTION_REJECT, timestamp_ns, reason, None
        )

    def checkpoint(self) -> OmsCheckpoint:
        return OmsCheckpoint(
            1,
            self.orders,
            self.fills,
            self.transitions,
            tuple(sorted(self._event_digests.items())),
            self.scheduler.event_bus.ledger.snapshot().entries,
            tuple(self._pending_batch_plans[key] for key in sorted(self._pending_batch_plans)),
            tuple(sorted(self._initial_positions, key=lambda item: str(item.instrument_id))),
            self._initial_applied_fill_ids,
            tuple(self._batch_results[key] for key in sorted(self._batch_results)),
        )

    @classmethod
    def restore(
        cls,
        ledger: PortfolioLedger,
        scheduler: EventScheduler,
        identity_resolver: Callable[[InstrumentId], InstrumentIdentity],
        checkpoint: OmsCheckpoint,
        *,
        fill_model: FillModel | None = None,
        cost_engine: ExecutionCostEngine | None = None,
    ) -> OrderManager:
        manager = cls(
            ledger,
            scheduler,
            identity_resolver,
            fill_model=fill_model,
            cost_engine=cost_engine,
        )
        ledger_fills = dict(ledger.state.applied_fills)
        for item in checkpoint.fills:
            fill_id = str(item.fill.fill_id)
            digest = sha256(canonical_json_bytes(item.fill)).hexdigest()
            if ledger_fills.get(fill_id) != digest:
                raise ValueError("OMS checkpoint fill does not reconcile to portfolio ledger")
        manager._orders = {str(item.intent.order_id): item for item in checkpoint.orders}
        manager._fills = {str(item.fill.fill_id): item for item in checkpoint.fills}
        for item in checkpoint.fills:
            manager._fill_idempotency.register(item.fill)
        manager._transitions = list(checkpoint.transitions)
        manager._event_digests = dict(checkpoint.event_digests)
        manager._initial_positions = checkpoint.initial_positions
        manager._initial_applied_fill_ids = checkpoint.initial_applied_fill_ids
        manager._pending_batch_plans = {
            plan.batch.batch_id: plan for plan in checkpoint.pending_batch_plans
        }
        manager._batch_results = {
            result.batch_id: result for result in checkpoint.completed_batch_results
        }
        manager._batch_event_to_batch = {
            event_id: plan.batch.batch_id
            for plan in manager._pending_batch_plans.values()
            for event_id in plan.pending_event_ids
        }
        manager.scheduler.event_bus.ledger = IdempotencyLedger.restore(
            IdempotencySnapshot(1, checkpoint.stage4_idempotency_entries),
            max_entries=manager.scheduler.event_bus.ledger.max_entries,
        )
        try:
            manager._assert_reconciled()
        except RuntimeError as exc:
            raise ValueError("OMS checkpoint does not reconcile with portfolio ledger") from exc
        return manager

    def _commit_order_transition(
        self,
        updated: OrderRecord,
        previous: OrderRecord,
        event_type: LifecycleEvent,
        timestamp_ns: TimestampNs,
        reason: str,
        event_id: str | None,
    ) -> None:
        key = str(updated.intent.order_id)
        if timestamp_ns.value < previous.updated_at_ns.value:
            raise ValueError("order lifecycle timestamp cannot move backwards")
        self._orders[key] = updated
        self._append_transition(
            updated,
            previous.state,
            event_type,
            updated.state,
            timestamp_ns,
            previous.cumulative_filled_quantity.amount,
            updated.cumulative_filled_quantity.amount,
            previous.leaves_quantity.amount,
            updated.leaves_quantity.amount,
            reason,
            event_id,
        )

    def _append_transition(
        self,
        record: OrderRecord,
        previous_state: OrderState | None,
        event_type: LifecycleEvent,
        next_state: OrderState,
        timestamp_ns: TimestampNs,
        filled_before: Decimal,
        filled_after: Decimal,
        leaves_before: Decimal,
        leaves_after: Decimal,
        reason: str,
        event_id: str | None = None,
    ) -> None:
        transition_id = (
            event_id
            or sha256(
                canonical_json_bytes(
                    (
                        str(record.intent.order_id),
                        None if previous_state is None else previous_state.value,
                        event_type.value,
                        next_state.value,
                        timestamp_ns.value,
                        filled_before,
                        filled_after,
                        leaves_before,
                        leaves_after,
                        reason,
                    )
                )
            ).hexdigest()
        )
        transition = OrderTransition(
            str(record.intent.order_id),
            previous_state,
            event_type,
            next_state,
            transition_id,
            timestamp_ns,
            filled_before,
            filled_after,
            leaves_before,
            leaves_after,
            reason,
        )
        digest = sha256(canonical_json_bytes(transition)).hexdigest()
        prior = self._event_digests.get(transition_id)
        if prior is not None:
            if prior != digest:
                raise ValueError("order transition event ID was reused with conflicting content")
            return
        self._event_digests[transition_id] = digest
        self._transitions.append(transition)
