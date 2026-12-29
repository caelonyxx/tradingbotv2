"""Scheduler-coordinated deterministic OMS with ledger-owned financial state."""

from __future__ import annotations

from dataclasses import dataclass, replace
from decimal import Decimal, localcontext
from hashlib import sha256
from typing import cast

from momentum_research_lab.domain.enums import EventType, OrderSide, OrderType
from momentum_research_lab.domain.events import EVENT_ENVELOPE_SCHEMA_VERSION, EventEnvelope
from momentum_research_lab.domain.identifiers import EventId, OrderId, SourceId
from momentum_research_lab.domain.instruments import InstrumentIdentity
from momentum_research_lab.domain.orders import OrderIntent
from momentum_research_lab.domain.primitives import Price, TimestampNs
from momentum_research_lab.engine.events.dispatcher import EventBus
from momentum_research_lab.engine.events.handlers import HandlerRegistration
from momentum_research_lab.engine.events.idempotency import IdempotencyLedger
from momentum_research_lab.engine.events.payloads import OmsEventPayload
from momentum_research_lab.engine.events.registry import build_default_event_registry
from momentum_research_lab.engine.events.results import (
    DispatchResult,
    HandlerResult,
    StateTransitionProposal,
)
from momentum_research_lab.engine.scheduler.event_queue import EventQueue
from momentum_research_lab.engine.scheduler.scheduler import EventScheduler, SchedulerStep
from momentum_research_lab.execution.config import ExecutionConfig
from momentum_research_lab.execution.costs.cost_models import ExecutionCostEngine
from momentum_research_lab.execution.oms.checkpoint import ExecutionCheckpoint
from momentum_research_lab.execution.oms.execution_reports import OmsExecutionReport
from momentum_research_lab.execution.oms.expiration import evaluate_expiration
from momentum_research_lab.execution.oms.fill_models import FillModel, NextOpenAssumedFullFill
from momentum_research_lab.execution.oms.fill_processing import build_simulated_fill
from momentum_research_lab.execution.oms.fills import SimulatedFill
from momentum_research_lab.execution.oms.history import OrderHistory
from momentum_research_lab.execution.oms.idempotency import FillIdempotency
from momentum_research_lab.execution.oms.order_records import (
    TERMINAL_STATES,
    OmsAction,
    OrderManagerSnapshot,
    OrderRecord,
    OrderState,
    OrderTransition,
    ReplaceRequest,
)
from momentum_research_lab.execution.oms.reconciliation import OmsReconciliation, reconcile_orders
from momentum_research_lab.execution.oms.rejection import OrderRejection, RejectionCode
from momentum_research_lab.execution.oms.state_machine import transition_order
from momentum_research_lab.execution.precision import MarketOrderConstraints, validate_market_order
from momentum_research_lab.execution.prices import ExecutionPrice
from momentum_research_lab.infrastructure.serialization import canonical_json_bytes
from momentum_research_lab.portfolio.account import PortfolioAccount
from momentum_research_lab.portfolio.journal import LedgerJournal
from momentum_research_lab.portfolio.ledger import PortfolioLedger


@dataclass(frozen=True, slots=True)
class OmsCommitProposal:
    order: OrderRecord
    transition: OrderTransition | None
    fill: SimulatedFill | None = None
    identity: InstrumentIdentity | None = None
    duplicate_fill: bool = False
    rejection: OrderRejection | None = None
    ledger_already_applied: bool = False


def build_oms_scheduler() -> EventScheduler:
    """Build the canonical Stage 4 scheduler with the registered OMS payload."""
    registry = build_default_event_registry()
    bus = EventBus(registry)
    queue = EventQueue(registry)
    return EventScheduler(bus, queue)


class OrderManager:
    """Single-writer OMS; every mutation is committed by a Stage 4 scheduled event."""

    HANDLER_ID = "stage-6-oms-order-manager"

    def __init__(
        self,
        ledger: PortfolioLedger,
        scheduler: EventScheduler,
        snapshot: OrderManagerSnapshot | None = None,
    ) -> None:
        self.ledger = ledger
        self.scheduler = scheduler
        self._orders: dict[OrderId, OrderRecord] = {}
        self._fills: dict[str, SimulatedFill] = {}
        self._fill_idempotency = FillIdempotency()
        self._history = OrderHistory()
        self._rejections: list[OrderRejection] = []
        if snapshot is not None:
            if snapshot.schema_version != 1:
                raise ValueError("unsupported OMS snapshot schema")
            self._orders = {item.order_id: item for item in snapshot.orders}
            self._history = OrderHistory(snapshot.transitions)
            self._rejections = list(snapshot.rejections)
            self._fill_idempotency = FillIdempotency(snapshot.fill_digests)
            for item in snapshot.fill_records:
                if not isinstance(item, SimulatedFill):
                    raise TypeError("OMS snapshot contains an invalid simulated fill")
                self._fills[str(item.fill.fill_id)] = item
            result = reconcile_orders(
                tuple(self._orders.values()), tuple(self._fills.values()), self.ledger
            )
            if not result.passed:
                raise ValueError("OMS snapshot does not reconcile to its fill records")
        self.scheduler.event_bus.register_handler(
            HandlerRegistration(
                self.HANDLER_ID,
                frozenset({EventType.OMS_EVENT}),
                0,
                self._handle_event,
            )
        )

    @property
    def orders(self) -> tuple[OrderRecord, ...]:
        return tuple(sorted(self._orders.values(), key=lambda item: str(item.order_id)))

    @property
    def fills(self) -> tuple[SimulatedFill, ...]:
        return tuple(self._fills[key] for key in sorted(self._fills))

    @property
    def history(self) -> tuple[OrderTransition, ...]:
        return self._history.transitions

    @property
    def rejections(self) -> tuple[OrderRejection, ...]:
        return tuple(self._rejections)

    def order(self, order_id: OrderId) -> OrderRecord:
        try:
            return self._orders[order_id]
        except KeyError as exc:
            raise KeyError(f"unknown OMS order: {order_id}") from exc

    @classmethod
    def restore(
        cls,
        account: PortfolioAccount,
        checkpoint: ExecutionCheckpoint,
        journal: LedgerJournal | None = None,
    ) -> OrderManager:
        if checkpoint.account_id != account.account_id:
            raise ValueError("execution checkpoint account identity mismatch")
        ledger = PortfolioLedger.restore(account, checkpoint.ledger, journal)
        registry = build_default_event_registry()
        bus = EventBus(
            registry,
            IdempotencyLedger(snapshot=checkpoint.scheduler.idempotency),
        )
        scheduler = EventScheduler.restore(
            checkpoint.scheduler,
            bus,
            EventQueue(registry),
        )
        manager = cls(ledger, scheduler, checkpoint.oms)
        manager.reconcile()
        return manager

    def checkpoint(self) -> ExecutionCheckpoint:
        model_ids = tuple(sorted({item.execution_model_id for item in self.orders}))
        revisions = tuple(
            sorted(
                {
                    str(item.intent.dataset_revision_id)
                    for item in self.orders
                    if item.intent.dataset_revision_id is not None
                }
            )
        )
        configuration_hashes = tuple(
            sorted({item.intent.configuration_hash for item in self.orders})
        )
        return ExecutionCheckpoint(
            1,
            self.ledger.account.account_id,
            self.ledger.checkpoint(),
            self.scheduler.snapshot(),
            self.snapshot(),
            model_ids,
            revisions,
            configuration_hashes,
        )

    def snapshot(self) -> OrderManagerSnapshot:
        return OrderManagerSnapshot(
            1,
            self.orders,
            self.history,
            self._fill_idempotency.snapshot(),
            self.fills,
            tuple(self._rejections),
        )

    def schedule(
        self,
        action: OmsAction,
        timestamp_ns: TimestampNs,
        *,
        order_intent: OrderIntent | None = None,
        order_id: OrderId | None = None,
        reason: str | None = None,
        simulated_fill: SimulatedFill | None = None,
        instrument_identity: InstrumentIdentity | None = None,
        replace_request: ReplaceRequest | None = None,
        rejection_code: RejectionCode | None = None,
        delivery_id: str | None = None,
    ) -> EventId:
        payload = OmsEventPayload(
            action,
            timestamp_ns,
            order_intent,
            order_id,
            reason,
            simulated_fill,
            instrument_identity,
            replace_request,
            None if rejection_code is None else rejection_code.value,
        )
        if delivery_id is not None and not delivery_id.strip():
            raise ValueError("delivery ID must be nonempty when supplied")
        digest = sha256(
            canonical_json_bytes({"payload": payload, "delivery_id": delivery_id})
        ).hexdigest()
        event_id = EventId(digest)
        event = EventEnvelope(
            event_id=event_id,
            event_type=EventType.OMS_EVENT,
            source_id=SourceId("momentum-research-lab"),
            ingest_ts_ns=timestamp_ns,
            schema_version=EVENT_ENVELOPE_SCHEMA_VERSION,
            payload=payload,
            available_at_ns=timestamp_ns,
            barrier_ts_ns=timestamp_ns,
            idempotency_key=f"oms:{digest}",
            producer_category="oms",
        )
        self.scheduler.schedule(event)
        return event_id

    def submit(self, intent: OrderIntent, timestamp_ns: TimestampNs) -> EventId:
        return self.schedule(OmsAction.NEW, timestamp_ns, order_intent=intent)

    def submit_batch(
        self, intents: tuple[OrderIntent, ...], timestamp_ns: TimestampNs
    ) -> tuple[EventId, ...]:
        """Preflight account-level self-cross and schedule a canonical sell-first batch."""
        self.validate_no_self_cross(intents)
        if any(item.account_id != self.ledger.account.account_id for item in intents):
            raise ValueError("execution batch contains an intent for another account")
        ordered = tuple(
            sorted(
                intents,
                key=lambda item: (
                    0 if item.side is OrderSide.SELL else 1,
                    str(item.instrument_id),
                    str(item.order_id),
                ),
            )
        )
        if len({item.order_id for item in ordered}) != len(ordered):
            raise ValueError("execution batch contains duplicate order IDs")
        return tuple(self.submit(item, timestamp_ns) for item in ordered)

    def validate(self, order_id: OrderId, timestamp_ns: TimestampNs) -> EventId:
        return self.schedule(OmsAction.VALIDATED, timestamp_ns, order_id=order_id)

    def reject(
        self,
        order_id: OrderId,
        timestamp_ns: TimestampNs,
        reason: str,
        code: RejectionCode = RejectionCode.INVALID_PROPOSAL,
    ) -> EventId:
        return self.schedule(
            OmsAction.REJECT,
            timestamp_ns,
            order_id=order_id,
            reason=reason,
            rejection_code=code,
        )

    def process_open(
        self,
        order_id: OrderId,
        execution_price: ExecutionPrice,
        identity: InstrumentIdentity,
        *,
        fill_model: FillModel | None = None,
        cost_engine: ExecutionCostEngine | None = None,
        delivery_id: str | None = None,
    ) -> SimulatedFill:
        """Generate a fill from the exact eligible open and enqueue it for scheduler commit."""
        order = self.order(order_id)
        model = fill_model or NextOpenAssumedFullFill()
        if execution_price.timestamp_ns.value != order.eligible_at_ns.value:
            raise ValueError("opening reference does not match order eligibility")
        if execution_price.dataset_revision_id != order.intent.dataset_revision_id:
            raise ValueError("opening reference dataset revision mismatch")
        if model.model_id != order.execution_model_id and fill_model is None:
            raise ValueError("default fill model identity differs from accepted order")
        allocation = model.allocate(order)
        sequence = sum(1 for item in self.fills if item.fill.order_id == order_id) + 1
        engine = cost_engine or ExecutionCostEngine.from_execution_config(ExecutionConfig())
        simulated = build_simulated_fill(
            order,
            allocation,
            execution_price,
            identity,
            engine,
            fill_sequence=sequence,
            model_id=model.model_id,
            model_version=model.model_version,
        )
        self.schedule_fill(simulated, identity, delivery_id=delivery_id)
        return simulated

    def schedule_fill(
        self,
        simulated_fill: SimulatedFill,
        identity: InstrumentIdentity,
        *,
        delivery_id: str | None = None,
    ) -> EventId:
        return self.schedule(
            OmsAction.FILL,
            simulated_fill.fill.execution_ts_ns,
            order_id=simulated_fill.fill.order_id,
            simulated_fill=simulated_fill,
            instrument_identity=identity,
            delivery_id=delivery_id,
        )

    def request_cancel(self, order_id: OrderId, timestamp_ns: TimestampNs) -> EventId:
        return self.schedule(OmsAction.CANCEL_REQUEST, timestamp_ns, order_id=order_id)

    def acknowledge_cancel(self, order_id: OrderId, timestamp_ns: TimestampNs) -> EventId:
        return self.schedule(OmsAction.CANCEL_ACK, timestamp_ns, order_id=order_id)

    def reject_cancel(self, order_id: OrderId, timestamp_ns: TimestampNs, reason: str) -> EventId:
        return self.schedule(
            OmsAction.CANCEL_REJECT, timestamp_ns, order_id=order_id, reason=reason
        )

    def request_replace(
        self, order_id: OrderId, timestamp_ns: TimestampNs, request: ReplaceRequest
    ) -> EventId:
        return self.schedule(
            OmsAction.REPLACE_REQUEST,
            timestamp_ns,
            order_id=order_id,
            replace_request=request,
        )

    def acknowledge_replace(
        self, order_id: OrderId, timestamp_ns: TimestampNs, request: ReplaceRequest
    ) -> EventId:
        return self.schedule(
            OmsAction.REPLACE_ACK,
            timestamp_ns,
            order_id=order_id,
            replace_request=request,
        )

    def reject_replace(self, order_id: OrderId, timestamp_ns: TimestampNs, reason: str) -> EventId:
        return self.schedule(
            OmsAction.REPLACE_REJECT, timestamp_ns, order_id=order_id, reason=reason
        )

    def expire(self, order_id: OrderId, timestamp_ns: TimestampNs, reason: str) -> EventId:
        decision = evaluate_expiration(
            self.order(order_id), timestamp_ns, valid_open_available=False
        )
        if not decision.expired:
            raise ValueError(decision.reason)
        return self.schedule(OmsAction.EXPIRE, timestamp_ns, order_id=order_id, reason=reason)

    def mark_orphaned(self, order_id: OrderId, timestamp_ns: TimestampNs, reason: str) -> EventId:
        return self.schedule(
            OmsAction.MARK_ORPHANED, timestamp_ns, order_id=order_id, reason=reason
        )

    def require_reconciliation(
        self, order_id: OrderId, timestamp_ns: TimestampNs, reason: str
    ) -> EventId:
        return self.schedule(
            OmsAction.REQUIRE_RECONCILIATION,
            timestamp_ns,
            order_id=order_id,
            reason=reason,
        )

    def process_next(self, through: TimestampNs | None = None) -> SchedulerStep | None:
        return self.scheduler.process_next(self._commit, through=through)

    def process_all(self, through: TimestampNs | None = None) -> tuple[SchedulerStep, ...]:
        steps: list[SchedulerStep] = []
        while True:
            step = self.process_next(through)
            if step is None:
                return tuple(steps)
            steps.append(step)

    def execution_report(self, order_id: OrderId) -> OmsExecutionReport:
        order = self.order(order_id)
        average_price = None
        if order.cumulative_filled_quantity.amount > 0:
            with localcontext() as ctx:
                ctx.prec = 34
                notional = sum(
                    (
                        item.fill.fill_quantity.amount * item.fill.fill_price.amount
                        for item in self.fills
                        if item.fill.order_id == order_id
                    ),
                    Decimal(0),
                )
                average_price = Price(notional / order.cumulative_filled_quantity.amount)
        return OmsExecutionReport(
            order.order_id,
            order.state,
            order.requested_quantity,
            order.cumulative_filled_quantity,
            order.leaves_quantity,
            average_price,
            order.created_at_ns,
            next(
                (item.timestamp_ns for item in reversed(self.history) if item.order_id == order_id),
                order.created_at_ns,
            ),
            order.rejection_reason,
        )

    def reconcile(self) -> OmsReconciliation:
        result = reconcile_orders(self.orders, self.fills, self.ledger)
        if not result.passed:
            raise ValueError("OMS cumulative fills do not reconcile to unique fill records")
        return result

    def _handle_event(self, event: EventEnvelope) -> HandlerResult:
        payload = cast(OmsEventPayload, event.payload)
        proposal = self._prepare(payload, str(event.event_id))
        transition_id = sha256(
            canonical_json_bytes({"event_id": str(event.event_id), "action": payload.action})
        ).hexdigest()
        return HandlerResult(
            self.HANDLER_ID,
            (
                StateTransitionProposal(
                    transition_id,
                    "oms-state-commit",
                    proposal,
                ),
            ),
        )

    def _prepare(self, payload: OmsEventPayload, event_id: str) -> OmsCommitProposal:
        action = OmsAction(payload.action)
        if action is OmsAction.NEW:
            assert payload.order_intent is not None
            intent = payload.order_intent
            if intent.eligible_execution_timestamp_ns is None:
                raise ValueError("accepted order requires an eligible execution timestamp")
            if intent.dataset_revision_id is None:
                raise ValueError("accepted order requires a pinned dataset revision")
            if intent.order_id in self._orders:
                raise ValueError("order ID already exists in OMS")
            client_id = f"client-{intent.order_id}"
            unsupported = intent.order_type is not OrderType.MARKET
            wrong_account = intent.account_id != self.ledger.account.account_id
            reason = (
                "initial simulated execution supports market orders only"
                if unsupported
                else "order intent account differs from the OMS account"
                if wrong_account
                else None
            )
            order = OrderRecord(
                intent.order_id,
                client_id,
                None,
                intent.instrument_id,
                intent.side,
                intent.strategy_id,
                intent.run_id,
                intent.proposal_id or str(intent.order_id),
                intent.idempotency_key or str(intent.order_id),
                payload.timestamp_ns,
                intent.eligible_execution_timestamp_ns,
                intent.execution_model_id or "NEXT_OPEN_ASSUMED_FULL_FILL",
                intent,
                OrderState.REJECTED if unsupported or wrong_account else OrderState.NEW_PENDING,
                intent.requested_quantity,
                type(intent.requested_quantity)(Decimal(0)),
                intent.requested_quantity,
                rejection_reason=reason,
            )
            rejection = None
            if unsupported or wrong_account:
                assert reason is not None
                rejection = self._rejection(
                    order,
                    RejectionCode.UNSUPPORTED_ORDER_TYPE
                    if unsupported
                    else RejectionCode.INVALID_PROPOSAL,
                    reason,
                    payload.timestamp_ns,
                )
            transition_action = OmsAction.REJECT if unsupported or wrong_account else action
            transition_reason = reason or "order created"
            return OmsCommitProposal(
                order,
                self._transition(
                    None,
                    order,
                    transition_action,
                    event_id,
                    payload.timestamp_ns,
                    transition_reason,
                ),
                rejection=rejection,
            )

        assert payload.order_id is not None
        current = self.order(payload.order_id)
        if action is OmsAction.FILL:
            assert payload.simulated_fill is not None
            assert payload.instrument_identity is not None
            simulated = cast(SimulatedFill, payload.simulated_fill)
            fill = simulated.fill
            duplicate = self._fill_idempotency.check(fill)
            if duplicate:
                return OmsCommitProposal(
                    current, None, simulated, payload.instrument_identity, True
                )
            ledger_fill_digests = dict(self.ledger.state.applied_fills)
            ledger_digest = ledger_fill_digests.get(str(fill.fill_id))
            fill_digest = FillIdempotency.digest(fill)
            ledger_already_applied = ledger_digest is not None
            if ledger_already_applied and ledger_digest != fill_digest:
                raise ValueError("ledger fill ID exists with conflicting content")
            if current.state not in {
                OrderState.ACKED,
                OrderState.PARTIALLY_FILLED,
                OrderState.CANCEL_PENDING,
                OrderState.REPLACE_PENDING,
            }:
                raise ValueError("fill received for an order that is not fill-eligible")
            if (
                fill.order_id != current.order_id
                or fill.instrument_id != current.intent.instrument_id
            ):
                raise ValueError("fill identity differs from accepted order")
            if (
                fill.side is not current.side
                or fill.fill_quantity.amount > current.leaves_quantity.amount
            ):
                raise ValueError("fill side or quantity violates accepted leaves")
            if fill.execution_ts_ns.value != current.eligible_at_ns.value:
                raise ValueError("fill timestamp differs from eligible execution boundary")
            if simulated.dataset_revision_id != current.intent.dataset_revision_id:
                raise ValueError("fill dataset revision differs from accepted order")
            if payload.instrument_identity.instrument_id != current.intent.instrument_id:
                return self._reject_fill(
                    current,
                    event_id,
                    payload.timestamp_ns,
                    RejectionCode.INVALID_INSTRUMENT,
                    "fill instrument metadata identity mismatch",
                )
            if not ledger_already_applied and (
                payload.instrument_identity.quote_currency != self.ledger.account.account_currency
            ):
                return self._reject_fill(
                    current,
                    event_id,
                    payload.timestamp_ns,
                    RejectionCode.INVALID_ACCOUNT_CURRENCY,
                    "fill quote currency differs from account currency",
                )
            intent = current.intent
            constraint_reason = None
            if not ledger_already_applied:
                if intent.quantity_step is None:
                    return self._reject_fill(
                        current,
                        event_id,
                        payload.timestamp_ns,
                        RejectionCode.INVALID_QUANTITY_STEP,
                        "accepted order lacks validated market quantity step",
                    )
                constraints = MarketOrderConstraints(
                    intent.quantity_step.amount,
                    None if intent.minimum_quantity is None else intent.minimum_quantity.amount,
                    None if intent.maximum_quantity is None else intent.maximum_quantity.amount,
                    intent.minimum_notional,
                    intent.maximum_notional,
                )
                constraint_reason = validate_market_order(
                    fill.fill_quantity.amount, fill.fill_price, constraints
                )
            if constraint_reason is not None:
                lowered = constraint_reason.lower()
                code = (
                    RejectionCode.BELOW_MINIMUM_QUANTITY
                    if "minimum quantity" in lowered
                    else RejectionCode.BELOW_MINIMUM_NOTIONAL
                    if "minimum notional" in lowered
                    else RejectionCode.INVALID_QUANTITY_STEP
                )
                return self._reject_fill(
                    current, event_id, payload.timestamp_ns, code, constraint_reason
                )
            if not ledger_already_applied and fill.side is OrderSide.BUY:
                required_cash = fill.fill_quantity.amount * fill.fill_price.amount + fill.fee
                if required_cash > self.ledger.available_cash.amount:
                    return self._reject_fill(
                        current,
                        event_id,
                        payload.timestamp_ns,
                        RejectionCode.INSUFFICIENT_CASH,
                        "simulated fill exceeds available account cash",
                    )
            elif not ledger_already_applied:
                position = self.ledger.position(fill.instrument_id)
                if position is None or fill.fill_quantity.amount > position.quantity:
                    return self._reject_fill(
                        current,
                        event_id,
                        payload.timestamp_ns,
                        RejectionCode.INSUFFICIENT_INVENTORY,
                        "simulated sale exceeds available inventory",
                    )
            new_cum = current.cumulative_filled_quantity.amount + fill.fill_quantity.amount
            new_leaves = current.leaves_quantity.amount - fill.fill_quantity.amount
            new_state = OrderState.FILLED if new_leaves == 0 else OrderState.PARTIALLY_FILLED
            updated = replace(
                current,
                cumulative_filled_quantity=type(current.cumulative_filled_quantity)(new_cum),
                leaves_quantity=type(current.leaves_quantity)(new_leaves),
                state=new_state,
                cancel_requested=(
                    current.cancel_requested or current.state is OrderState.CANCEL_PENDING
                ),
            )
            transition = self._transition(
                current,
                updated,
                action,
                event_id,
                payload.timestamp_ns,
                "unique simulated fill",
            )
            return OmsCommitProposal(
                updated,
                transition,
                simulated,
                payload.instrument_identity,
                ledger_already_applied=ledger_already_applied,
            )

        if action is OmsAction.REJECT:
            updated = transition_order(current, action, reason=payload.reason)
            code = RejectionCode(payload.rejection_code or RejectionCode.INVALID_PROPOSAL.value)
            rejection = self._rejection(
                current, code, payload.reason or "order rejected", payload.timestamp_ns
            )
            transition = self._transition(
                current,
                updated,
                action,
                event_id,
                payload.timestamp_ns,
                payload.reason or code.value,
            )
            return OmsCommitProposal(updated, transition, rejection=rejection)

        if action is OmsAction.CANCEL_ACK and current.state is OrderState.FILLED:
            transition = self._transition(
                current,
                current,
                action,
                event_id,
                payload.timestamp_ns,
                "late cancel acknowledgment after full fill",
            )
            return OmsCommitProposal(current, transition)
        if action is OmsAction.REPLACE_ACK:
            request = cast(ReplaceRequest | None, payload.replace_request)
            if request is None or current.pending_replace != request:
                transition = self._transition(
                    current,
                    current,
                    action,
                    event_id,
                    payload.timestamp_ns,
                    "stale or mismatched replacement acknowledgment ignored",
                )
                return OmsCommitProposal(current, transition)
            if request.replacement_sequence <= current.replacement_sequence:
                transition = self._transition(
                    current,
                    current,
                    action,
                    event_id,
                    payload.timestamp_ns,
                    "non-monotonic replacement acknowledgment ignored",
                )
                return OmsCommitProposal(current, transition)
            if request.requested_leaves_quantity.amount > current.leaves_quantity.amount:
                raise ValueError("replacement cannot increase accepted leaves quantity")
            current_filled = current.cumulative_filled_quantity.amount
            replacement_leaves = request.requested_leaves_quantity.amount
            new_requested = current_filled + replacement_leaves
            updated = replace(
                current,
                client_order_id=request.new_client_order_id,
                original_client_order_id=(
                    current.original_client_order_id or current.client_order_id
                ),
                replacement_sequence=request.replacement_sequence,
                requested_quantity=type(current.requested_quantity)(new_requested),
                leaves_quantity=request.requested_leaves_quantity,
                state=(
                    OrderState.PARTIALLY_FILLED
                    if current.cumulative_filled_quantity.amount > 0
                    else OrderState.ACKED
                ),
                prior_state=None,
                pending_replace=None,
            )
            transition = self._transition(
                current,
                updated,
                action,
                event_id,
                payload.timestamp_ns,
                "replacement acknowledged",
            )
            return OmsCommitProposal(updated, transition)

        if (
            action in (OmsAction.MARK_ORPHANED, OmsAction.REQUIRE_RECONCILIATION)
            and current.state in TERMINAL_STATES
        ):
            transition = self._transition(
                current,
                current,
                action,
                event_id,
                payload.timestamp_ns,
                "recovery marker ignored for terminal order",
            )
            return OmsCommitProposal(current, transition)

        if action is OmsAction.REPLACE_REQUEST:
            request = cast(ReplaceRequest | None, payload.replace_request)
            assert request is not None
            if current.state not in (OrderState.ACKED, OrderState.PARTIALLY_FILLED):
                raise ValueError("replace request requires a working order")
            if request.original_client_order_id != current.client_order_id:
                raise ValueError("replace chain original client order ID mismatch")
            if request.replacement_sequence <= current.replacement_sequence:
                raise ValueError("replacement sequence must advance")
            if request.requested_leaves_quantity.amount > current.leaves_quantity.amount:
                raise ValueError("replacement cannot increase accepted leaves quantity")
            updated = replace(
                current,
                state=OrderState.REPLACE_PENDING,
                prior_state=current.state,
                pending_replace=request,
            )
        elif action is OmsAction.CANCEL_REQUEST:
            updated = transition_order(current, action)
        elif action in (
            OmsAction.VALIDATED,
            OmsAction.REJECT,
            OmsAction.CANCEL_REJECT,
            OmsAction.REPLACE_REJECT,
            OmsAction.EXPIRE,
        ):
            updated = transition_order(current, action, reason=payload.reason)
        elif action is OmsAction.CANCEL_ACK:
            updated = transition_order(current, action)
        elif action is OmsAction.MARK_ORPHANED:
            updated = replace(current, state=OrderState.ORPHANED, rejection_reason=payload.reason)
        elif action is OmsAction.REQUIRE_RECONCILIATION:
            updated = replace(
                current,
                state=OrderState.UNKNOWN_RECONCILE,
                rejection_reason=payload.reason,
            )
        else:
            raise ValueError(f"unsupported OMS action: {action.value}")
        transition = self._transition(
            current, updated, action, event_id, payload.timestamp_ns, payload.reason or action.value
        )
        return OmsCommitProposal(updated, transition)

    @staticmethod
    def _rejection(
        order: OrderRecord,
        code: RejectionCode,
        reason: str,
        timestamp_ns: TimestampNs,
    ) -> OrderRejection:
        return OrderRejection(
            order.order_id,
            code,
            reason,
            timestamp_ns.value,
            sha256(canonical_json_bytes(order.intent)).hexdigest(),
        )

    def _reject_fill(
        self,
        current: OrderRecord,
        event_id: str,
        timestamp_ns: TimestampNs,
        code: RejectionCode,
        reason: str,
    ) -> OmsCommitProposal:
        updated = replace(
            current,
            state=OrderState.REJECTED,
            rejection_reason=reason,
            cancel_requested=False,
            pending_replace=None,
        )
        transition = self._transition(
            current, updated, OmsAction.REJECT, event_id, timestamp_ns, reason
        )
        rejection = self._rejection(current, code, reason, timestamp_ns)
        return OmsCommitProposal(updated, transition, rejection=rejection)

    def _commit(self, dispatch: DispatchResult) -> None:
        for handler_result in dispatch.handler_results:
            for item in handler_result.transitions:
                proposal = cast(OmsCommitProposal, item.payload)
                if proposal.fill is not None and not proposal.duplicate_fill:
                    assert proposal.identity is not None
                    if not proposal.ledger_already_applied:
                        self.ledger.apply_fill(
                            proposal.fill.fill,
                            proposal.identity,
                            source_reference=f"oms:{proposal.fill.execution_model_id}",
                            event_id=str(dispatch.event_id),
                        )
                    self._fill_idempotency.commit(proposal.fill.fill)
                    self._fills[str(proposal.fill.fill.fill_id)] = proposal.fill
                if proposal.transition is not None:
                    self._history = self._history.append(proposal.transition)
                if proposal.rejection is not None:
                    self._rejections.append(proposal.rejection)
                self._orders[proposal.order.order_id] = proposal.order

    @staticmethod
    def _transition(
        previous: OrderRecord | None,
        updated: OrderRecord,
        action: OmsAction,
        event_id: str,
        timestamp_ns: TimestampNs,
        reason: str,
    ) -> OrderTransition:
        before_filled = (
            Decimal(0) if previous is None else previous.cumulative_filled_quantity.amount
        )
        before_leaves = Decimal(0) if previous is None else previous.leaves_quantity.amount
        transition_id = sha256(
            canonical_json_bytes(
                {"event_id": event_id, "order_id": str(updated.order_id), "action": action}
            )
        ).hexdigest()
        return OrderTransition(
            transition_id,
            updated.order_id,
            OrderState.NEW_PENDING if previous is None else previous.state,
            action,
            updated.state,
            event_id,
            timestamp_ns,
            before_filled,
            updated.cumulative_filled_quantity.amount,
            before_leaves,
            updated.leaves_quantity.amount,
            reason,
        )

    @staticmethod
    def validate_no_self_cross(
        intents: tuple[OrderIntent, ...],
    ) -> None:
        seen: dict[tuple[str, int], set[str]] = {}
        for intent in intents:
            if intent.eligible_execution_timestamp_ns is None:
                raise ValueError("self-cross guard requires execution eligibility")
            key = (str(intent.instrument_id), intent.eligible_execution_timestamp_ns.value)
            sides = seen.setdefault(key, set())
            sides.add(intent.side.value)
            if len(sides) > 1:
                raise ValueError("opposing intents for one instrument and execution boundary")
