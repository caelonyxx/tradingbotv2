"""Adversarial validation tests for immutable OMS records and fill models."""

from dataclasses import fields, replace
from decimal import Decimal
from hashlib import sha256
from types import SimpleNamespace

import pytest

from momentum_research_lab.domain.enums import EventType, LiquidityFlag, OrderSide, OrderType
from momentum_research_lab.domain.events import EventEnvelope
from momentum_research_lab.domain.identifiers import (
    DatasetRevisionId,
    EventId,
    FillId,
    InstrumentId,
    OrderId,
    RunId,
    StrategyId,
    VenueId,
)
from momentum_research_lab.domain.instruments import InstrumentIdentity
from momentum_research_lab.domain.orders import OrderIntent
from momentum_research_lab.domain.primitives import Currency, Money, Price, Quantity, TimestampNs
from momentum_research_lab.engine.events.dispatcher import EventBus
from momentum_research_lab.engine.events.payloads import OrderLifecyclePayload
from momentum_research_lab.engine.events.registry import build_default_event_registry
from momentum_research_lab.engine.replay.journal_records import (
    event_from_primitive,
    event_to_primitive,
)
from momentum_research_lab.engine.scheduler.event_queue import EventQueue
from momentum_research_lab.engine.scheduler.scheduler import EventScheduler
from momentum_research_lab.execution.costs.cost_models import (
    ExecutionCostEngine,
    ExecutionCostScenario,
    ExecutionCostScenarioName,
)
from momentum_research_lab.execution.execution_batches import ExecutionBatch
from momentum_research_lab.execution.oms.batch import (
    BatchCashSnapshot,
    BuyAffordabilityDecision,
    PendingBatchPlan,
    PostExecutionAccountSnapshot,
)
from momentum_research_lab.execution.oms.execution_reports import OrderExecutionReport
from momentum_research_lab.execution.oms.fill_models import (
    DeterministicPartialFillModel,
    FillModelContext,
    FillSlice,
    NextOpenAssumedFullFill,
)
from momentum_research_lab.execution.oms.fills import Fill, SimulatedFillRecord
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
)
from momentum_research_lab.execution.oms.order_manager import OrderManager
from momentum_research_lab.execution.oms.order_records import OrderRecord as PublicOrderRecord
from momentum_research_lab.execution.oms.reconciliation import reconcile_oms
from momentum_research_lab.execution.oms.rejection import OrderRejectionCode as PublicRejectionCode
from momentum_research_lab.execution.oms.state_machine import TERMINAL_STATES, OrderStateMachine
from momentum_research_lab.execution.oms.transitions import OrderTransition as PublicOrderTransition
from momentum_research_lab.execution.prices import ExecutionPrice
from momentum_research_lab.execution.rebalance import PlanningRejection, PlanningRejectionCode
from momentum_research_lab.portfolio.account import PortfolioAccount
from momentum_research_lab.portfolio.ledger import PortfolioLedger


def _intent(
    *, order_type: OrderType = OrderType.MARKET, model_id: str = "NEXT_OPEN_ASSUMED_FULL_FILL"
) -> OrderIntent:
    return OrderIntent(
        OrderId("contract-order"),
        InstrumentId("BTC-USDT"),
        OrderSide.BUY,
        order_type,
        Quantity(Decimal("2")),
        TimestampNs(10),
        StrategyId("strategy"),
        RunId("run"),
        price_limit=Price(Decimal("100")) if order_type is OrderType.LIMIT else None,
        account_id="account",
        proposal_id="a" * 64,
        decision_reference_price=Price(Decimal("100")),
        eligible_execution_timestamp_ns=TimestampNs(20),
        quantity_step=Quantity(Decimal("0.1")),
        metadata_revision_id="metadata-r1",
        execution_model_id=model_id,
        configuration_hash="b" * 64,
        dataset_revision_id=DatasetRevisionId("revision-1"),
        idempotency_key="c" * 64,
        minimum_quantity=Quantity(Decimal("0.1")),
    )


def _pending_record() -> OrderRecord:
    intent = _intent()
    return OrderRecord(
        intent,
        "client-1",
        None,
        OrderState.NEW_PENDING,
        Quantity(Decimal(0)),
        Quantity(Decimal(0)),
        Quantity(Decimal(0)),
        TimestampNs(11),
        TimestampNs(11),
    )


def _manager_with_fill() -> tuple[OrderManager, SimulatedFillRecord]:
    account = PortfolioAccount(
        "account",
        Currency("USDT"),
        Money(Decimal("10000"), Currency("USDT")),
        TimestampNs(1),
        sha256(b"cfg").hexdigest(),
    )
    ledger = PortfolioLedger(account)
    registry = build_default_event_registry()
    scheduler = EventScheduler(EventBus(registry), EventQueue(registry))
    identity = InstrumentIdentity(
        InstrumentId("BTC-USDT"),
        VenueId("SPOT"),
        "BTC/USDT",
        Currency("BTC"),
        Currency("USDT"),
        "BTCUSDT",
    )
    manager = OrderManager(
        ledger,
        scheduler,
        lambda _: identity,
        cost_engine=ExecutionCostEngine.from_scenario(
            ExecutionCostScenario.named(ExecutionCostScenarioName.BASELINE)
        ),
    )
    record = manager.submit(_intent(), TimestampNs(11))
    manager.acknowledge(record.intent.order_id, TimestampNs(12))
    price = ExecutionPrice(
        Price(Decimal("100")), TimestampNs(20), DatasetRevisionId("revision-1"), "open-20"
    )
    manager.schedule_fills(record.intent.order_id, price)
    manager.process_next()
    return manager, manager.fills[0]


def _valid_transition() -> OrderTransition:
    return OrderTransition(
        "contract-order",
        OrderState.ACKED,
        LifecycleEvent.PARTIAL_FILL,
        OrderState.PARTIALLY_FILLED,
        "event-1",
        TimestampNs(20),
        Decimal(0),
        Decimal("0.5"),
        Decimal("2"),
        Decimal("1.5"),
        "partial fill",
    )


def test_public_oms_contract_exports_are_stable() -> None:
    assert PublicOrderRecord is OrderRecord
    assert PublicRejectionCode is OrderRejectionCode
    assert PublicOrderTransition is OrderTransition
    assert TERMINAL_STATES == {
        OrderState.FILLED,
        OrderState.CANCELED,
        OrderState.REJECTED,
        OrderState.EXPIRED,
    }


@pytest.mark.parametrize(
    "client_id, sequence, quantity, message",
    [
        ("", 1, Decimal("1"), "client order ID"),
        ("new", 0, Decimal("1"), "sequence"),
        ("new", 1, Decimal(0), "positive"),
    ],
)
def test_pending_replacement_rejects_invalid_identity_or_quantity(
    client_id, sequence, quantity, message
) -> None:
    with pytest.raises(ValueError, match=message):
        PendingReplacement(client_id, sequence, Quantity(quantity), TimestampNs(10))


def test_pending_replacement_rejects_boolean_sequence() -> None:
    with pytest.raises(ValueError, match="sequence"):
        PendingReplacement("new", True, Quantity(Decimal("1")), TimestampNs(10))


@pytest.mark.parametrize(
    "changes, message",
    [
        ({"client_order_id": ""}, "client order ID"),
        ({"original_client_order_id": ""}, "original client"),
        ({"updated_at_ns": TimestampNs(10)}, "cannot precede"),
        ({"accepted_quantity": Quantity(Decimal("1"))}, "equal cumulative fills"),
        (
            {
                "accepted_quantity": Quantity(Decimal("3")),
                "cumulative_filled_quantity": Quantity(Decimal("2")),
                "leaves_quantity": Quantity(Decimal("1")),
            },
            "cannot exceed",
        ),
        ({"fill_ids": ("same", "same")}, "must be unique"),
    ],
)
def test_order_record_rejects_invalid_invariants(changes, message) -> None:
    with pytest.raises(ValueError, match=message):
        replace(_pending_record(), **changes)


def test_order_record_rejects_unaccepted_quantity_and_filled_leaves() -> None:
    pending = _pending_record()
    with pytest.raises(ValueError, match="unaccepted order"):
        replace(
            pending,
            accepted_quantity=Quantity(Decimal("1")),
            leaves_quantity=Quantity(Decimal("1")),
        )
    with pytest.raises(ValueError, match="filled order"):
        replace(
            pending,
            state=OrderState.FILLED,
            accepted_quantity=Quantity(Decimal("2")),
            cumulative_filled_quantity=Quantity(Decimal("1")),
            leaves_quantity=Quantity(Decimal("1")),
        )


def test_rejected_order_requires_structured_reason() -> None:
    with pytest.raises(ValueError, match="structured reason"):
        replace(_pending_record(), state=OrderState.REJECTED)


def test_pending_replacement_requires_replace_pending_state() -> None:
    pending = PendingReplacement("new-client", 1, Quantity(Decimal("1")), TimestampNs(12))
    with pytest.raises(ValueError, match="REPLACE_PENDING"):
        replace(_pending_record(), pending_replacement=pending)


def test_order_transition_rejects_invalid_identity_version_and_quantities() -> None:
    transition = _valid_transition()
    with pytest.raises(ValueError, match="nonempty"):
        replace(transition, event_id="")
    with pytest.raises(ValueError, match="unsupported"):
        replace(transition, transition_version=2)
    with pytest.raises(ValueError, match="finite and nonnegative"):
        replace(transition, filled_quantity_before=Decimal("NaN"))
    with pytest.raises(ValueError, match="cannot decrease"):
        replace(transition, filled_quantity_before=Decimal("1"), filled_quantity_after=Decimal("0"))


def test_order_transition_rejects_unapproved_leaves_increase() -> None:
    transition = _valid_transition()
    with pytest.raises(ValueError, match="cannot increase"):
        replace(
            transition,
            event_type=LifecycleEvent.PARTIAL_FILL,
            leaves_quantity_before=Decimal("1"),
            leaves_quantity_after=Decimal("2"),
        )


def test_order_transition_allows_leaves_increase_on_replacement() -> None:
    transition = _valid_transition()
    updated = replace(
        transition,
        event_type=LifecycleEvent.REPLACE_ACK,
        leaves_quantity_before=Decimal("1"),
        leaves_quantity_after=Decimal("1.5"),
    )
    assert updated.leaves_quantity_after == Decimal("1.5")


def test_oms_checkpoint_rejects_schema_order_fill_and_event_duplicates() -> None:
    manager, fill = _manager_with_fill()
    checkpoint = manager.checkpoint()
    with pytest.raises(ValueError, match="schema"):
        replace(checkpoint, schema_version=2)
    with pytest.raises(ValueError, match="unique and canonically ordered"):
        OmsCheckpoint(1, checkpoint.orders + checkpoint.orders, checkpoint.fills, (), ())
    with pytest.raises(ValueError, match="fill IDs"):
        OmsCheckpoint(1, checkpoint.orders, (fill, fill), (), ())
    with pytest.raises(ValueError, match="event IDs"):
        OmsCheckpoint(1, checkpoint.orders, checkpoint.fills, (), (("event", "a"), ("event", "b")))


def test_checkpoint_restores_stage4_lifecycle_event_idempotency() -> None:
    manager = _new_manager()
    record = manager.submit(_intent(), TimestampNs(11))
    payload = OrderLifecyclePayload(str(record.intent.order_id), "restart-ack-1")
    manager.schedule_lifecycle_event(EventType.OMS_ORDER_ACKNOWLEDGED, payload, TimestampNs(12))
    manager.process_next()
    checkpoint = manager.checkpoint()
    assert checkpoint.stage4_idempotency_entries
    restored = OrderManager.restore(
        manager.ledger,
        make_scheduler_for_test(),
        lambda _: InstrumentIdentity(
            InstrumentId("BTC-USDT"),
            VenueId("SPOT"),
            "BTC/USDT",
            Currency("BTC"),
            Currency("USDT"),
            "BTCUSDT",
        ),
        checkpoint,
    )
    restored.schedule_lifecycle_event(EventType.OMS_ORDER_ACKNOWLEDGED, payload, TimestampNs(12))
    duplicate_step = restored.process_next()
    assert duplicate_step is not None
    assert restored.get_order(record.intent.order_id).state is OrderState.ACKED


def test_checkpoint_rejects_unsorted_fills_and_malformed_event_digests() -> None:
    manager, record = _active_manager(
        fill_model=DeterministicPartialFillModel((Decimal("0.5"), Decimal("0.5")))
    )
    price = ExecutionPrice(
        Price(Decimal("100")), TimestampNs(20), DatasetRevisionId("revision-1"), "open"
    )
    manager.schedule_fills(record.intent.order_id, price)
    manager.process_next()
    manager.process_next()
    checkpoint = manager.checkpoint()
    assert len(checkpoint.fills) == 2
    reversed_fills = tuple(reversed(checkpoint.fills))
    with pytest.raises(ValueError, match="canonically ordered"):
        OmsCheckpoint(
            1, checkpoint.orders, reversed_fills, checkpoint.transitions, checkpoint.event_digests
        )
    with pytest.raises(ValueError, match="event digest is invalid"):
        OmsCheckpoint(
            1, checkpoint.orders, checkpoint.fills, checkpoint.transitions, (("bad", "short"),)
        )


def test_fill_slice_rejects_zero_quantity_and_negative_ordinal() -> None:
    with pytest.raises(ValueError, match="positive"):
        FillSlice(Quantity(Decimal(0)), 0)
    with pytest.raises(ValueError, match="nonnegative integer"):
        FillSlice(Quantity(Decimal("1")), -1)
    with pytest.raises(ValueError, match="nonnegative integer"):
        FillSlice(Quantity(Decimal("1")), 1.5)


def test_fill_model_context_requires_exact_eligible_timestamp_and_revision() -> None:
    manager, _ = _manager_with_fill()
    record = manager.orders[0]
    with pytest.raises(ValueError, match="exact eligible"):
        FillModelContext(
            record,
            ExecutionPrice(
                Price(Decimal("100")), TimestampNs(21), DatasetRevisionId("revision-1"), "open"
            ),
        )
    with pytest.raises(ValueError, match="dataset revision"):
        FillModelContext(
            record,
            ExecutionPrice(
                Price(Decimal("100")), TimestampNs(20), DatasetRevisionId("other"), "open"
            ),
        )


def test_next_open_fill_model_rejects_limit_and_returns_empty_for_zero_leaves() -> None:
    model = NextOpenAssumedFullFill()
    limit_intent = _intent(order_type=OrderType.LIMIT)
    limit_record = replace(
        _pending_record(),
        intent=limit_intent,
        state=OrderState.ACKED,
        accepted_quantity=Quantity(Decimal("2")),
        leaves_quantity=Quantity(Decimal("2")),
    )
    price = ExecutionPrice(
        Price(Decimal("100")), TimestampNs(20), DatasetRevisionId("revision-1"), "open"
    )
    with pytest.raises(ValueError, match="unsupported order type"):
        model.generate(FillModelContext(limit_record, price))
    zero_leaves = replace(
        _pending_record(),
        state=OrderState.ACKED,
        accepted_quantity=Quantity(Decimal("2")),
        cumulative_filled_quantity=Quantity(Decimal("2")),
        leaves_quantity=Quantity(Decimal(0)),
    )
    assert model.generate(FillModelContext(zero_leaves, price)) == ()


def test_partial_fill_model_rejects_invalid_configuration_and_capacity() -> None:
    with pytest.raises(ValueError, match="at least one"):
        DeterministicPartialFillModel(())
    with pytest.raises(ValueError, match="finite positive"):
        DeterministicPartialFillModel((Decimal(0),))
    model = DeterministicPartialFillModel((Decimal("3"),))
    manager, _ = _manager_with_fill()
    record = manager.orders[0]
    with pytest.raises(ValueError, match="unsupported order type"):
        model.generate(
            FillModelContext(
                replace(
                    record, intent=_intent(order_type=OrderType.LIMIT, model_id=model.model_id)
                ),
                ExecutionPrice(
                    Price(Decimal("100")), TimestampNs(20), DatasetRevisionId("revision-1"), "open"
                ),
            )
        )


def test_simulated_fill_record_rejects_missing_provenance_and_mismatched_cost() -> None:
    manager, fill = _manager_with_fill()
    with pytest.raises(ValueError, match="idempotency key"):
        replace(fill, idempotency_key="")
    with pytest.raises(ValueError, match="market-data event"):
        replace(fill, market_data_event_id="")
    with pytest.raises(ValueError, match="model identity"):
        replace(fill, execution_model_id="")
    with pytest.raises(ValueError, match="dataset revision"):
        replace(fill, dataset_revision_id="")
    with pytest.raises(ValueError, match="cost report fill identity"):
        replace(fill, cost_report=replace(fill.cost_report, fill_id=FillId("different-fill")))


def test_history_rejects_duplicate_transition_and_filters_orders() -> None:
    transition = _valid_transition()
    history = OrderHistory((transition,))
    assert history.for_order("contract-order") == (transition,)
    assert history.for_order("missing") == ()
    with pytest.raises(ValueError, match="unique"):
        OrderHistory((transition, transition))
    with pytest.raises(ValueError, match="overwritten"):
        history.append(transition)
    appended = history.append(
        replace(
            transition,
            event_type=LifecycleEvent.FULL_FILL,
            next_state=OrderState.FILLED,
            event_id="event-2",
            timestamp_ns=TimestampNs(21),
            filled_quantity_before=Decimal("0.5"),
            filled_quantity_after=Decimal("2"),
            leaves_quantity_before=Decimal("1.5"),
            leaves_quantity_after=Decimal(0),
            reason="full fill",
        )
    )
    assert len(appended.transitions) == 2


def test_execution_report_rejects_invalid_identity_and_reconciliation() -> None:
    report = OrderExecutionReport(
        "order",
        OrderState.ACKED,
        Quantity(Decimal("2")),
        Quantity(Decimal("1")),
        Quantity(Decimal("1")),
        None,
        TimestampNs(10),
        TimestampNs(11),
    )
    assert report.state is OrderState.ACKED
    with pytest.raises(ValueError, match="nonempty"):
        replace(report, order_id="")
    with pytest.raises(ValueError, match="do not reconcile"):
        replace(report, leaves_quantity=Quantity(Decimal("2")))
    with pytest.raises(ValueError, match="precedes"):
        replace(report, updated_at_ns=TimestampNs(9))


def test_rejected_execution_report_requires_reason() -> None:
    with pytest.raises(ValueError, match="structured reason"):
        OrderExecutionReport(
            "order",
            OrderState.REJECTED,
            Quantity(Decimal(0)),
            Quantity(Decimal(0)),
            Quantity(Decimal(0)),
            None,
            TimestampNs(10),
            TimestampNs(10),
        )


def test_idempotency_snapshot_rejects_duplicate_and_invalid_entries() -> None:
    with pytest.raises(ValueError, match="duplicate IDs"):
        FillIdempotencyLedger.restore((("fill", "a" * 64), ("fill", "b" * 64)))
    with pytest.raises(ValueError, match="invalid identity"):
        FillIdempotencyLedger.restore((("fill", "not-a-digest"),))


def test_fill_processing_fails_if_scheduled_event_disappears() -> None:
    class MissingSchedulerManager:
        fills = ()

        def schedule_fills(self, order_id, execution_price):
            return (object(),)

        def process_next(self):
            return None

    from momentum_research_lab.execution.oms.fill_processing import FillProcessor

    processor = FillProcessor(MissingSchedulerManager())
    with pytest.raises(RuntimeError, match="disappeared"):
        processor.process_open("order", object())


def _new_manager(*, fill_model=None, identity_resolver=None) -> OrderManager:
    account = PortfolioAccount(
        "account",
        Currency("USDT"),
        Money(Decimal("10000"), Currency("USDT")),
        TimestampNs(1),
        sha256(b"cfg").hexdigest(),
    )
    ledger = PortfolioLedger(account)
    registry = build_default_event_registry()
    scheduler = EventScheduler(EventBus(registry), EventQueue(registry))
    identity = InstrumentIdentity(
        InstrumentId("BTC-USDT"),
        VenueId("SPOT"),
        "BTC/USDT",
        Currency("BTC"),
        Currency("USDT"),
        "BTCUSDT",
    )
    return OrderManager(
        ledger,
        scheduler,
        identity_resolver or (lambda _: identity),
        fill_model=fill_model,
        cost_engine=ExecutionCostEngine.from_scenario(
            ExecutionCostScenario.named(ExecutionCostScenarioName.BASELINE)
        ),
    )


def _active_manager(*, fill_model=None, identity_resolver=None):
    manager = _new_manager(fill_model=fill_model, identity_resolver=identity_resolver)
    model_id = (fill_model or NextOpenAssumedFullFill()).model_id
    intent = _intent(model_id=model_id)
    record = manager.submit(intent, TimestampNs(11))
    if record.state is OrderState.NEW_PENDING:
        record = manager.acknowledge(record.intent.order_id, TimestampNs(12))
    return manager, record


@pytest.mark.parametrize(
    "intent, created_at, expected",
    [
        (
            replace(_intent(), account_id="other"),
            TimestampNs(11),
            OrderRejectionCode.INVALID_PROPOSAL,
        ),
        (
            replace(_intent(), execution_model_id="OTHER"),
            TimestampNs(11),
            OrderRejectionCode.UNSUPPORTED_ORDER_TYPE,
        ),
        (
            replace(_intent(), dataset_revision_id=None),
            TimestampNs(11),
            OrderRejectionCode.FUTURE_DATA_VIOLATION,
        ),
        (
            replace(_intent(), eligible_execution_timestamp_ns=None),
            TimestampNs(11),
            OrderRejectionCode.MISSING_OPEN_PRICE,
        ),
        (
            replace(_intent(), metadata_revision_id=None),
            TimestampNs(11),
            OrderRejectionCode.UNKNOWN_HISTORICAL_CONSTRAINTS,
        ),
        (
            replace(_intent(), quantity_step=None),
            TimestampNs(11),
            OrderRejectionCode.UNKNOWN_HISTORICAL_CONSTRAINTS,
        ),
        (
            replace(_intent(), decision_reference_price=None),
            TimestampNs(11),
            OrderRejectionCode.INVALID_REFERENCE_PRICE,
        ),
        (
            replace(_intent(), proposal_id=None),
            TimestampNs(11),
            OrderRejectionCode.INVALID_PROPOSAL,
        ),
        (
            replace(_intent(), idempotency_key=None),
            TimestampNs(11),
            OrderRejectionCode.INVALID_PROPOSAL,
        ),
        (
            replace(_intent(), requested_quantity=Quantity(Decimal("2.05"))),
            TimestampNs(11),
            OrderRejectionCode.INVALID_QUANTITY_STEP,
        ),
        (
            replace(_intent(), minimum_quantity=Quantity(Decimal("3"))),
            TimestampNs(11),
            OrderRejectionCode.BELOW_MINIMUM_QUANTITY,
        ),
        (
            replace(_intent(), minimum_notional=Decimal("300")),
            TimestampNs(11),
            OrderRejectionCode.BELOW_MINIMUM_NOTIONAL,
        ),
        (
            replace(_intent(), maximum_quantity=Quantity(Decimal("1"))),
            TimestampNs(11),
            OrderRejectionCode.INVALID_PROPOSAL,
        ),
        (
            replace(_intent(), maximum_notional=Decimal("100")),
            TimestampNs(11),
            OrderRejectionCode.INVALID_PROPOSAL,
        ),
        (_intent(), TimestampNs(9), OrderRejectionCode.INVALID_PROPOSAL),
        (_intent(), TimestampNs(20), OrderRejectionCode.EXPIRED_ORDER),
    ],
)
def test_order_submission_rejects_invalid_contracts(intent, created_at, expected) -> None:
    manager = _new_manager()
    record = manager.submit(intent, created_at)
    assert record.state is OrderState.REJECTED
    assert record.rejection_code is expected
    assert record.intent == intent


def test_order_manager_ack_reject_cancel_replace_and_recovery_error_paths() -> None:
    for accepted, expected in (
        (Quantity(Decimal("3")), "no greater than requested"),
        (Quantity(Decimal("1.05")), "quantity step"),
    ):
        manager = _new_manager()
        record = manager.submit(_intent(), TimestampNs(11))
        with pytest.raises(ValueError, match=expected):
            manager.acknowledge(record.intent.order_id, TimestampNs(12), accepted_quantity=accepted)

    for intent_update, accepted, expected in (
        ({"minimum_quantity": Quantity(Decimal("3"))}, None, "minimum quantity"),
        ({"minimum_notional": Decimal("300")}, None, "minimum notional"),
        ({"decision_reference_price": None}, None, "pinned decision reference"),
    ):
        manager = _new_manager()
        record = manager.submit(_intent(), TimestampNs(11))
        updated_intent = replace(record.intent, **intent_update)
        manager._orders[str(record.intent.order_id)] = replace(record, intent=updated_intent)
        with pytest.raises(ValueError, match=expected):
            manager.acknowledge(record.intent.order_id, TimestampNs(12), accepted_quantity=accepted)

    manager = _new_manager()
    record = manager.submit(_intent(), TimestampNs(11))
    with pytest.raises(ValueError, match="rejection reason"):
        manager.reject(
            record.intent.order_id, OrderRejectionCode.INVALID_PROPOSAL, "", TimestampNs(12)
        )
    manager.acknowledge(record.intent.order_id, TimestampNs(12))
    with pytest.raises(ValueError, match="only NEW_PENDING"):
        manager.reject(
            record.intent.order_id, OrderRejectionCode.INVALID_PROPOSAL, "late", TimestampNs(13)
        )

    manager, record = _active_manager()
    no_leaves = replace(
        record,
        state=OrderState.CANCEL_PENDING,
        accepted_quantity=Quantity(Decimal(0)),
        leaves_quantity=Quantity(Decimal(0)),
        pending_cancel=True,
    )
    manager._orders[str(record.intent.order_id)] = no_leaves
    with pytest.raises(ValueError, match="no leaves"):
        manager.acknowledge_cancel(record.intent.order_id, TimestampNs(13))

    manager, record = _active_manager()
    with pytest.raises(ValueError, match="no matching pending request"):
        manager.acknowledge_replace(record.intent.order_id, 1, TimestampNs(13))

    manager, record = _active_manager()
    manager.schedule_fills(
        record.intent.order_id,
        ExecutionPrice(
            Price(Decimal("100")),
            TimestampNs(20),
            DatasetRevisionId("revision-1"),
            "late-replace-open",
        ),
    )
    manager.process_next()
    late = manager.reject_replace(record.intent.order_id, 0, TimestampNs(21))
    assert late.state is OrderState.FILLED

    manager = _new_manager()
    record = manager.submit(_intent(), TimestampNs(11))
    with pytest.raises(ValueError, match="only active accepted orders"):
        manager.expire(record.intent.order_id, TimestampNs(20), "no open")
    with pytest.raises(ValueError, match="accepted nonterminal"):
        manager.mark_orphaned(record.intent.order_id, TimestampNs(12), "orphaned")

    assert (
        OrderManager._map_planning_rejection("unrecognized-code")
        is OrderRejectionCode.INVALID_PROPOSAL
    )
    with pytest.raises(ValueError, match="unsupported OMS lifecycle event"):
        manager.schedule_lifecycle_event(
            EventType.SIMULATED_FILL_RECORDED,
            OrderLifecyclePayload(str(record.intent.order_id), "unsupported-event"),
            TimestampNs(12),
        )


def test_order_manager_fill_builder_rejects_invalid_models_and_commissions() -> None:
    manager, record = _active_manager()
    manager.fill_model = SimpleNamespace(
        model_id=record.intent.execution_model_id,
        model_version="1",
        generate=lambda context: (
            FillSlice(Quantity(context.order.leaves_quantity.amount + Decimal("1")), 0),
        ),
    )
    price = ExecutionPrice(
        Price(Decimal("100")), TimestampNs(20), DatasetRevisionId("revision-1"), "oversize-open"
    )
    with pytest.raises(ValueError, match="beyond accepted leaves"):
        manager._build_fill_events(record, price, source_priority=0, source_sequence=0)

    manager, record = _active_manager()
    manager.cost_engine = SimpleNamespace(
        calculate_fill_terms=lambda *args: SimpleNamespace(
            fill_price=Price(Decimal("100")),
            commission=SimpleNamespace(amount=Decimal("-1")),
        )
    )
    with pytest.raises(ValueError, match="finite nonnegative amount"):
        manager._build_fill_events(record, price, source_priority=0, source_sequence=0)


def test_schedule_batch_rejects_invalid_identity_provenance_and_duplicate_inputs() -> None:
    manager = _new_manager()
    with pytest.raises(TypeError, match="ExecutionBatch"):
        manager.schedule_batch(object())
    batch = _execution_batch((), (), ())
    with pytest.raises(ValueError, match="account does not match"):
        manager.schedule_batch(replace(batch, account_id="other"))

    intent = _intent()
    price = ExecutionPrice(
        Price(Decimal("100")), TimestampNs(20), DatasetRevisionId("revision-1"), "batch-open"
    )
    duplicate_refs = _execution_batch(
        (),
        (intent,),
        ((InstrumentId("BTC-USDT"), price), (InstrumentId("BTC-USDT"), price)),
    )
    with pytest.raises(ValueError, match="duplicate price references"):
        manager.schedule_batch(duplicate_refs)

    second = replace(
        _intent(), order_id=OrderId("duplicate-key-order"), idempotency_key=intent.idempotency_key
    )
    duplicate_keys = _execution_batch((), (intent, second), ((InstrumentId("BTC-USDT"), price),))
    with pytest.raises(ValueError, match="unique nonempty order idempotency"):
        manager.schedule_batch(duplicate_keys)

    pending = PendingBatchPlan(batch, TimestampNs(20), (), (), (), (), ())
    manager._pending_batch_plans[batch.batch_id] = pending
    with pytest.raises(ValueError, match="conflicting execution content"):
        manager.schedule_batch(replace(batch, execution_config_hash="e" * 64))


def test_schedule_batch_rejects_planning_rejections_without_original_intents() -> None:
    manager = _new_manager()
    missing_sell = replace(
        _execution_batch((), (), ()),
        sell_rejections=(
            SimpleNamespace(
                instrument_id=InstrumentId("BTC-USDT"),
                code=PlanningRejectionCode.INVALID_INSTRUMENT,
                reason="missing original sell",
            ),
        ),
    )
    with pytest.raises(ValueError, match="sell planning rejection has no matching"):
        manager.schedule_batch(missing_sell)
    missing_buy = replace(
        _execution_batch((), (), ()),
        buy_rejections=(
            SimpleNamespace(
                instrument_id=InstrumentId("BTC-USDT"),
                code=PlanningRejectionCode.INVALID_INSTRUMENT,
                reason="missing original buy",
            ),
        ),
    )
    with pytest.raises(ValueError, match="buy planning rejection has no matching"):
        manager.schedule_batch(missing_buy)


def test_schedule_batch_finalizes_empty_batch_and_maps_all_planning_codes() -> None:
    manager = _new_manager()
    batch = _execution_batch((), (), ())
    result = manager.schedule_batch(batch)
    assert result.batch_id == batch.batch_id
    assert manager.schedule_batch(batch) is result
    assert manager._map_planning_rejection(PlanningRejectionCode.INVALID_INSTRUMENT) is (
        OrderRejectionCode.INVALID_INSTRUMENT
    )
    assert manager._map_planning_rejection(PlanningRejectionCode.INACTIVE_INSTRUMENT) is (
        OrderRejectionCode.INACTIVE_INSTRUMENT
    )
    assert manager._map_planning_rejection(
        PlanningRejectionCode.UNKNOWN_HISTORICAL_CONSTRAINTS
    ) is (OrderRejectionCode.UNKNOWN_HISTORICAL_CONSTRAINTS)
    assert manager._map_planning_rejection(PlanningRejectionCode.INVALID_QUANTITY_STEP) is (
        OrderRejectionCode.INVALID_QUANTITY_STEP
    )
    assert manager._map_planning_rejection(PlanningRejectionCode.BELOW_MINIMUM_QUANTITY) is (
        OrderRejectionCode.BELOW_MINIMUM_QUANTITY
    )
    assert manager._map_planning_rejection(PlanningRejectionCode.BELOW_MINIMUM_NOTIONAL) is (
        OrderRejectionCode.BELOW_MINIMUM_NOTIONAL
    )
    assert manager._map_planning_rejection(PlanningRejectionCode.ABOVE_MAXIMUM_QUANTITY) is (
        OrderRejectionCode.INVALID_PROPOSAL
    )
    assert manager._map_planning_rejection(PlanningRejectionCode.ABOVE_MAXIMUM_NOTIONAL) is (
        OrderRejectionCode.INVALID_PROPOSAL
    )
    assert manager._map_planning_rejection(PlanningRejectionCode.MISSING_DECISION_PRICE) is (
        OrderRejectionCode.INVALID_REFERENCE_PRICE
    )
    assert manager._map_planning_rejection(PlanningRejectionCode.INSUFFICIENT_CASH) is (
        OrderRejectionCode.INSUFFICIENT_CASH
    )


def test_oms_scheduler_handlers_reject_malformed_and_unknown_events() -> None:
    manager = _new_manager()
    lifecycle = manager.schedule_lifecycle_event(
        EventType.OMS_ORDER_ACKNOWLEDGED,
        OrderLifecyclePayload("handler-order", "handler-key"),
        TimestampNs(12),
    )
    with pytest.raises(ValueError, match="unsupported OMS lifecycle event"):
        manager.schedule_lifecycle_event(
            EventType.OMS_BUY_BATCH_READY,
            OrderLifecyclePayload("handler-order", "handler-key"),
            TimestampNs(12),
        )
    with pytest.raises(ValueError, match="unsupported OMS lifecycle event"):
        manager._apply_lifecycle_event(replace(lifecycle, event_type=EventType.OMS_BUY_BATCH_READY))
    with pytest.raises(TypeError, match="lifecycle event payload"):
        manager._handle_lifecycle_event(replace(lifecycle, payload=object()))
    with pytest.raises(ValueError, match="barrier timestamp"):
        manager._apply_lifecycle_event(replace(lifecycle, barrier_ts_ns=None))
    with pytest.raises(ValueError, match="unsupported event"):
        manager._handle_fill_event(lifecycle)
    with pytest.raises(TypeError, match="invalid payload"):
        manager._handle_fill_event(replace(lifecycle, event_type=EventType.SIMULATED_FILL_RECORDED))

    batch = _execution_batch((), (), ())
    ready = manager._build_buy_batch_ready_event(batch.batch_id, TimestampNs(20))
    with pytest.raises(TypeError, match="buy-batch event payload"):
        manager._handle_buy_batch_ready(replace(ready, payload=object()))
    with pytest.raises(ValueError, match="unknown batch"):
        manager._handle_buy_batch_ready(ready)
    manager._pending_batch_plans[batch.batch_id] = PendingBatchPlan(
        batch, TimestampNs(20), (), (), (), (), ()
    )
    with pytest.raises(ValueError, match="timestamp differs"):
        manager._handle_buy_batch_ready(
            manager._build_buy_batch_ready_event(batch.batch_id, TimestampNs(21))
        )
    with pytest.raises(ValueError, match="idempotency key differs"):
        manager._handle_buy_batch_ready(
            replace(ready, payload=replace(ready.payload, idempotency_key="wrong"))
        )


def test_oms_batch_commit_helpers_reject_invalid_transitions() -> None:
    manager = _new_manager()
    with pytest.raises(ValueError, match="unknown batch"):
        manager._record_post_sell_cash(
            BatchCashSnapshot("unknown-batch", Money(Decimal("1"), Currency("USDT")))
        )
    malformed_decision = object.__new__(BuyAffordabilityDecision)
    object.__setattr__(malformed_decision, "order_id", "unknown-order")
    object.__setattr__(malformed_decision, "timestamp_ns", TimestampNs(20))
    object.__setattr__(malformed_decision, "accepted_quantity", None)
    object.__setattr__(malformed_decision, "rejection_code", OrderRejectionCode.INSUFFICIENT_CASH)
    object.__setattr__(malformed_decision, "reason", None)
    object.__setattr__(malformed_decision, "transition_id", "bad-decision")
    with pytest.raises(ValueError, match="missing its structured reason"):
        manager._apply_buy_affordability(malformed_decision)
    batch = _execution_batch((), (), ())
    manager._pending_batch_plans[batch.batch_id] = PendingBatchPlan(
        batch, TimestampNs(20), (), (), (), (), ("pending-event",)
    )
    with pytest.raises(RuntimeError, match="events remain pending"):
        manager._finalize_batch(batch.batch_id)


def test_buy_batch_ready_handler_validates_open_provenance_and_identity() -> None:
    price = ExecutionPrice(
        Price(Decimal("100")), TimestampNs(19), DatasetRevisionId("revision-1"), "wrong-time-open"
    )
    manager, _, event = _pending_buy_batch(price=price)
    with pytest.raises(ValueError, match="exact eligible open"):
        manager._handle_buy_batch_ready(event)

    price = ExecutionPrice(
        Price(Decimal("100")),
        TimestampNs(20),
        DatasetRevisionId("other-revision"),
        "wrong-revision-open",
    )
    manager, _, event = _pending_buy_batch(price=price)
    with pytest.raises(ValueError, match="dataset revision"):
        manager._handle_buy_batch_ready(event)

    manager, _, event = _pending_buy_batch()
    manager.fill_model = SimpleNamespace(model_id="different-model")
    with pytest.raises(ValueError, match="execution model differs"):
        manager._handle_buy_batch_ready(event)

    manager, record, event = _pending_buy_batch()
    manager.identity_resolver = lambda instrument: SimpleNamespace(
        instrument_id=InstrumentId("OTHER-USDT"), quote_currency=Currency("USDT")
    )
    with pytest.raises(ValueError, match="not canonical"):
        manager._handle_buy_batch_ready(event)

    manager, record, event = _pending_buy_batch()
    manager.identity_resolver = lambda instrument: SimpleNamespace(
        instrument_id=instrument, quote_currency=Currency("BTC")
    )
    with pytest.raises(ValueError, match="quote currency"):
        manager._handle_buy_batch_ready(event)

    manager, record, event = _pending_buy_batch()
    manager._orders[str(record.intent.order_id)] = replace(
        record, intent=replace(record.intent, quantity_step=None)
    )
    with pytest.raises(ValueError, match="quantity-step constraints"):
        manager._handle_buy_batch_ready(event)


def test_buy_batch_ready_handler_rejects_unaffordable_and_invalid_buy_constraints() -> None:
    manager, _, event = _pending_buy_batch(cash=Decimal("1"))
    result = manager._handle_buy_batch_ready(event)
    decision = next(
        item.payload
        for item in result.transitions
        if item.transition_type == "APPLY_BUY_AFFORDABILITY"
    )
    assert decision.rejection_code is OrderRejectionCode.INSUFFICIENT_CASH

    intent = replace(_intent(), minimum_quantity=Quantity(Decimal("1")))
    manager, _, event = _pending_buy_batch(intent=intent, cash=Decimal("50"))
    result = manager._handle_buy_batch_ready(event)
    decision = next(
        item.payload
        for item in result.transitions
        if item.transition_type == "APPLY_BUY_AFFORDABILITY"
    )
    assert decision.rejection_code is OrderRejectionCode.BELOW_MINIMUM_QUANTITY

    intent = replace(_intent(), minimum_notional=Decimal("100"))
    manager, _, event = _pending_buy_batch(intent=intent, cash=Decimal("50"))
    result = manager._handle_buy_batch_ready(event)
    decision = next(
        item.payload
        for item in result.transitions
        if item.transition_type == "APPLY_BUY_AFFORDABILITY"
    )
    assert decision.rejection_code is OrderRejectionCode.BELOW_MINIMUM_NOTIONAL

    manager, record, event = _pending_buy_batch(cash=Decimal("50"))
    manager._orders[str(record.intent.order_id)] = replace(
        record, intent=replace(record.intent, decision_reference_price=None)
    )
    result = manager._handle_buy_batch_ready(event)
    decision = next(
        item.payload
        for item in result.transitions
        if item.transition_type == "APPLY_BUY_AFFORDABILITY"
    )
    assert decision.rejection_code is OrderRejectionCode.INVALID_REFERENCE_PRICE

    manager, _, event = _pending_buy_batch()
    manager.cost_engine = SimpleNamespace(
        calculate_fill_terms=lambda *args: SimpleNamespace(
            fill_price=Price(Decimal("100")),
            commission=SimpleNamespace(amount=Decimal("-500")),
        )
    )
    with pytest.raises(ValueError, match="buy affordability estimate is invalid"):
        manager._handle_buy_batch_ready(event)


def test_buy_batch_ready_handler_rounds_cost_overruns_and_respects_minimums() -> None:
    def overrun_cost(quantity, price, side, currency):
        fee = Decimal(0) if quantity.amount == Decimal("2") else Decimal("100")
        return SimpleNamespace(
            fill_price=Price(Decimal("100")),
            commission=SimpleNamespace(amount=fee),
        )

    manager, _, event = _pending_buy_batch(cash=Decimal("100"))
    manager.cost_engine = SimpleNamespace(calculate_fill_terms=overrun_cost)
    result = manager._handle_buy_batch_ready(event)
    rejected = next(
        item.payload
        for item in result.transitions
        if item.transition_type == "APPLY_BUY_AFFORDABILITY"
    )
    assert rejected.rejection_code is OrderRejectionCode.INSUFFICIENT_CASH

    intent = replace(_intent(), minimum_quantity=Quantity(Decimal("1")))
    manager, _, event = _pending_buy_batch(intent=intent, cash=Decimal("100"))
    manager.cost_engine = SimpleNamespace(calculate_fill_terms=overrun_cost)
    result = manager._handle_buy_batch_ready(event)
    rejected = next(
        item.payload
        for item in result.transitions
        if item.transition_type == "APPLY_BUY_AFFORDABILITY"
    )
    assert rejected.rejection_code is OrderRejectionCode.BELOW_MINIMUM_QUANTITY

    intent = replace(_intent(), minimum_notional=Decimal("100"))
    manager, _, event = _pending_buy_batch(intent=intent, cash=Decimal("100"))
    manager.cost_engine = SimpleNamespace(calculate_fill_terms=overrun_cost)
    result = manager._handle_buy_batch_ready(event)
    rejected = next(
        item.payload
        for item in result.transitions
        if item.transition_type == "APPLY_BUY_AFFORDABILITY"
    )
    assert rejected.rejection_code is OrderRejectionCode.BELOW_MINIMUM_NOTIONAL

    manager, _, event = _pending_buy_batch(cash=Decimal("100"))
    base_cost_engine = manager.cost_engine

    def recoverable_rounding_cost(quantity, price, side, currency):
        terms = base_cost_engine.calculate_fill_terms(quantity, price, side, currency)
        if Decimal("0.8") < quantity.amount <= Decimal("1"):
            return replace(
                terms,
                commission=replace(terms.commission, amount=Decimal("200")),
            )
        return terms

    manager.cost_engine = SimpleNamespace(calculate_fill_terms=recoverable_rounding_cost)
    result = manager._handle_buy_batch_ready(event)
    accepted = next(
        item.payload
        for item in result.transitions
        if item.transition_type == "APPLY_BUY_AFFORDABILITY"
    )
    assert accepted.accepted_quantity.amount == Decimal("0.8")


def test_buy_batch_ready_handler_expires_unfilled_sells_and_checks_payload_time() -> None:
    manager = _new_manager()
    sell = replace(
        _intent(),
        order_id=OrderId("unfilled-sell"),
        instrument_id=InstrumentId("BTC-USDT"),
        side=OrderSide.SELL,
        idempotency_key="a" * 64,
    )
    record = manager.submit(sell, TimestampNs(10))
    manager.acknowledge(record.intent.order_id, TimestampNs(11))
    price = ExecutionPrice(
        Price(Decimal("100")), TimestampNs(20), DatasetRevisionId("revision-1"), "sell-open"
    )
    batch = _execution_batch((sell,), (), ((sell.instrument_id, price),))
    manager._pending_batch_plans[batch.batch_id] = PendingBatchPlan(
        batch,
        TimestampNs(20),
        (str(record.intent.order_id),),
        (),
        (str(record.intent.order_id),),
        ((sell.instrument_id, price),),
        (),
    )
    event = manager._build_buy_batch_ready_event(batch.batch_id, TimestampNs(20))
    result = manager._handle_buy_batch_ready(event)
    assert len(result.derived_events) == 1
    assert result.derived_events[0].event_type is EventType.ORDER_EXPIRED

    buy_manager, _, buy_event = _pending_buy_batch()
    with pytest.raises(ValueError, match="payload timestamp differs"):
        buy_manager._handle_buy_batch_ready(
            replace(
                buy_event,
                payload=replace(buy_event.payload, execution_timestamp_ns=21),
            )
        )


def test_finalizing_pending_batch_captures_last_known_ledger_marks() -> None:
    manager, _ = _manager_with_fill()
    state = manager.ledger.state
    marked_positions = tuple(
        replace(
            position,
            market_price=Price(Decimal("100")),
            valuation_timestamp_ns=19,
        )
        for position in state.positions
    )
    manager.ledger._state = replace(state, positions=marked_positions)
    batch = _execution_batch((), (), ())
    manager._pending_batch_plans[batch.batch_id] = PendingBatchPlan(
        batch, TimestampNs(20), (), (), (), (), (), actual_post_sell_cash=None
    )
    manager._batch_event_to_batch["stale-batch-event"] = batch.batch_id
    result = manager._finalize_batch(batch.batch_id)
    assert result.actual_post_sell_cash == manager.ledger.available_cash
    assert result.post_execution_snapshot.valuation_snapshot is not None
    assert batch.batch_id not in manager._pending_batch_plans
    assert "stale-batch-event" not in manager._batch_event_to_batch


def test_order_manager_constructor_and_intent_validation_guards() -> None:
    manager = _new_manager()
    manager.scheduler.event_bus._handlers.pop(manager.handler_id)
    with pytest.raises(ValueError, match="lifecycle handler is already registered"):
        OrderManager(
            manager.ledger,
            manager.scheduler,
            manager.identity_resolver,
            fill_model=manager.fill_model,
            cost_engine=manager.cost_engine,
        )

    manager = _new_manager()
    manager.scheduler.event_bus._handlers.pop(manager.handler_id)
    manager.scheduler.event_bus._handlers.pop(manager.lifecycle_handler_id)
    with pytest.raises(ValueError, match="buy-batch handler is already registered"):
        OrderManager(
            manager.ledger,
            manager.scheduler,
            manager.identity_resolver,
            fill_model=manager.fill_model,
            cost_engine=manager.cost_engine,
        )

    base = _intent()
    invalid = object.__new__(OrderIntent)
    for item in fields(OrderIntent):
        object.__setattr__(invalid, item.name, getattr(base, item.name))
    object.__setattr__(invalid, "requested_quantity", Quantity(Decimal(0)))
    assert manager._validate_intent(invalid)[0] is OrderRejectionCode.INVALID_PROPOSAL


def test_expired_order_repairs_stale_leaves_and_records_duplicate_observations() -> None:
    manager, record = _active_manager()
    object.__setattr__(record, "state", OrderState.EXPIRED)
    manager._orders[str(record.intent.order_id)] = record
    repaired = manager.expire(record.intent.order_id, TimestampNs(20), "repair stale expiry")
    assert repaired.leaves_quantity.amount == 0
    assert repaired.accepted_quantity.amount == 0

    duplicate = manager.expire(record.intent.order_id, TimestampNs(21), "duplicate expiry")
    assert duplicate.state is OrderState.EXPIRED
    assert manager.transitions[-1].reason == "duplicate expiry observation"


def test_execution_report_rejects_unreconciled_requested_and_deviation_quantities() -> None:
    manager, record = _active_manager()
    report = manager.execution_report(record.intent.order_id)
    with pytest.raises(ValueError, match="requested quantity is below accepted"):
        replace(report, requested_quantity=Quantity(Decimal("1")))
    with pytest.raises(ValueError, match="target deviation does not reconcile"):
        replace(report, target_deviation_quantity=Quantity(Decimal(0)))


def test_lifecycle_event_matrix_routes_cancel_replace_expiry_reject_and_recovery() -> None:
    manager = _new_manager()
    record = manager.submit(_intent(), TimestampNs(11))
    manager.acknowledge(record.intent.order_id, TimestampNs(12))
    manager.schedule_lifecycle_event(
        EventType.ORDER_CANCEL_REQUESTED,
        OrderLifecyclePayload(str(record.intent.order_id), "cancel-request"),
        TimestampNs(13),
    )
    manager.process_next()
    assert manager.get_order(record.intent.order_id).state is OrderState.CANCEL_PENDING
    manager.schedule_lifecycle_event(
        EventType.OMS_ORDER_CANCEL_ACKNOWLEDGED,
        OrderLifecyclePayload(str(record.intent.order_id), "cancel-ack"),
        TimestampNs(14),
    )
    manager.process_next()
    assert manager.get_order(record.intent.order_id).state is OrderState.CANCELED

    manager = _new_manager()
    record = manager.submit(_intent(), TimestampNs(11))
    manager.acknowledge(record.intent.order_id, TimestampNs(12))
    manager.schedule_lifecycle_event(
        EventType.ORDER_REPLACE_REQUESTED,
        OrderLifecyclePayload(
            str(record.intent.order_id),
            "replace-request",
            client_order_id="replacement-client",
            requested_leaves_quantity="1",
        ),
        TimestampNs(13),
    )
    manager.process_next()
    assert manager.get_order(record.intent.order_id).state is OrderState.REPLACE_PENDING
    manager.schedule_lifecycle_event(
        EventType.ORDER_REPLACED,
        OrderLifecyclePayload(str(record.intent.order_id), "replace-ack", replacement_sequence=1),
        TimestampNs(14),
    )
    manager.process_next()
    assert manager.get_order(record.intent.order_id).leaves_quantity.amount == Decimal("1")

    manager = _new_manager()
    record = manager.submit(_intent(), TimestampNs(11))
    manager.acknowledge(record.intent.order_id, TimestampNs(12))
    manager.schedule_lifecycle_event(
        EventType.ORDER_REPLACE_REQUESTED,
        OrderLifecyclePayload(
            str(record.intent.order_id),
            "replace-request-reject",
            client_order_id="replacement-client",
            requested_leaves_quantity="1",
        ),
        TimestampNs(13),
    )
    manager.process_next()
    manager.schedule_lifecycle_event(
        EventType.ORDER_REPLACE_REJECTED,
        OrderLifecyclePayload(
            str(record.intent.order_id), "replace-reject", replacement_sequence=1
        ),
        TimestampNs(14),
    )
    manager.process_next()
    assert manager.get_order(record.intent.order_id).leaves_quantity.amount == Decimal("2")

    manager = _new_manager()
    record = manager.submit(_intent(), TimestampNs(11))
    manager.acknowledge(record.intent.order_id, TimestampNs(12))
    manager.schedule_lifecycle_event(
        EventType.ORDER_EXPIRED,
        OrderLifecyclePayload(str(record.intent.order_id), "expire-event", reason="no open"),
        TimestampNs(20),
    )
    manager.process_next()
    assert manager.get_order(record.intent.order_id).state is OrderState.EXPIRED

    manager = _new_manager()
    record = manager.submit(_intent(), TimestampNs(11))
    manager.schedule_lifecycle_event(
        EventType.OMS_ORDER_REJECTED,
        OrderLifecyclePayload(
            str(record.intent.order_id),
            "reject-event",
            rejection_code=OrderRejectionCode.INVALID_PROPOSAL.value,
            reason="invalid",
        ),
        TimestampNs(12),
    )
    manager.process_next()
    assert manager.get_order(record.intent.order_id).state is OrderState.REJECTED

    manager = _new_manager()
    record = manager.submit(_intent(), TimestampNs(11))
    manager.acknowledge(record.intent.order_id, TimestampNs(12))
    manager.schedule_lifecycle_event(
        EventType.OMS_ORDER_ORPHANED,
        OrderLifecyclePayload(str(record.intent.order_id), "orphan-event"),
        TimestampNs(13),
    )
    manager.process_next()
    assert manager.get_order(record.intent.order_id).state is OrderState.ORPHANED

    manager = _new_manager()
    record = manager.submit(_intent(), TimestampNs(11))
    manager.acknowledge(record.intent.order_id, TimestampNs(12))
    manager.schedule_lifecycle_event(
        EventType.OMS_ORDER_UNKNOWN,
        OrderLifecyclePayload(str(record.intent.order_id), "unknown-event"),
        TimestampNs(13),
    )
    manager.process_next()
    manager.schedule_lifecycle_event(
        EventType.OMS_ORDER_RECONCILED,
        OrderLifecyclePayload(str(record.intent.order_id), "reconciled-event"),
        TimestampNs(14),
    )
    manager.process_next()
    assert manager.get_order(record.intent.order_id).state is OrderState.ACKED


def test_lifecycle_event_payload_requirements_and_commit_transition_types() -> None:
    manager = _new_manager()
    record = manager.submit(_intent(), TimestampNs(11))
    invalid_cases = (
        (
            EventType.ORDER_REPLACE_REQUESTED,
            OrderLifecyclePayload(str(record.intent.order_id), "replace-missing-fields"),
            "replace request requires client ID",
        ),
        (
            EventType.ORDER_REPLACED,
            OrderLifecyclePayload(str(record.intent.order_id), "replace-ack-missing"),
            "requires replacement sequence",
        ),
        (
            EventType.ORDER_REPLACE_REJECTED,
            OrderLifecyclePayload(str(record.intent.order_id), "replace-reject-missing"),
            "requires replacement sequence",
        ),
        (
            EventType.OMS_ORDER_REJECTED,
            OrderLifecyclePayload(str(record.intent.order_id), "reject-missing"),
            "requires structured code and reason",
        ),
    )
    for event_type, payload, expected in invalid_cases:
        manager = _new_manager()
        record = manager.submit(_intent(), TimestampNs(11))
        manager.schedule_lifecycle_event(
            event_type, replace(payload, order_id=str(record.intent.order_id)), TimestampNs(12)
        )
        with pytest.raises(ValueError, match=expected):
            manager.process_next()

    manager = _new_manager()
    with pytest.raises(TypeError, match="OrderLifecyclePayload"):
        manager.schedule_lifecycle_event(
            EventType.OMS_ORDER_ACKNOWLEDGED, object(), TimestampNs(12)
        )
    for transition_type, message in (
        ("APPLY_ORDER_LIFECYCLE", "lifecycle transition"),
        ("RECORD_POST_SELL_CASH", "post-sell cash transition"),
        ("APPLY_BUY_AFFORDABILITY", "buy affordability transition"),
    ):
        dispatch = SimpleNamespace(
            event_id=EventId(f"malformed-{transition_type.lower()}"),
            handler_results=(
                SimpleNamespace(
                    transitions=(
                        SimpleNamespace(transition_type=transition_type, payload=object()),
                    )
                ),
            ),
        )
        with pytest.raises(TypeError, match=message):
            manager.commit_dispatch(dispatch)


def test_batch_rejection_commit_updates_plan_and_derived_event_links() -> None:
    manager = _new_manager()
    intent = _intent()
    record = manager.submit(intent, TimestampNs(10))
    batch = _execution_batch((), (intent,), ())
    plan = PendingBatchPlan(
        batch,
        TimestampNs(20),
        (),
        (str(record.intent.order_id),),
        (str(record.intent.order_id),),
        (),
        ("parent-event",),
    )
    manager._pending_batch_plans[batch.batch_id] = plan
    manager._batch_event_to_batch["parent-event"] = batch.batch_id
    manager._record_post_sell_cash(
        BatchCashSnapshot(batch.batch_id, Money(Decimal("9000"), Currency("USDT")))
    )
    manager._apply_buy_affordability(
        BuyAffordabilityDecision(
            str(record.intent.order_id),
            TimestampNs(20),
            None,
            OrderRejectionCode.INSUFFICIENT_CASH,
            "cash unavailable",
            "buy-reject-transition",
        )
    )
    updated = manager._pending_batch_plans[batch.batch_id]
    assert updated.accepted_buy_quantities[0][1].amount == 0
    assert updated.target_deviations[0][1].amount == record.intent.requested_quantity.amount
    assert manager.get_order(record.intent.order_id).state is OrderState.REJECTED

    child = manager._build_lifecycle_event(
        EventType.ORDER_EXPIRED,
        OrderLifecyclePayload("derived-order", "derived-expiry", reason="expired"),
        TimestampNs(20),
        source_priority=3,
        source_sequence=0,
        causation_id=EventId("parent-event"),
        correlation_id=EventId("parent-event"),
    )
    manager._commit_batch_dispatch(SimpleNamespace(event_id=EventId("parent-event")), (child,))
    assert str(child.event_id) in manager._pending_batch_plans[batch.batch_id].pending_event_ids
    assert manager._batch_event_to_batch[str(child.event_id)] == batch.batch_id


def test_batch_finalizer_and_restore_reject_invalid_reconciliation_baseline() -> None:
    manager, _ = _manager_with_fill()
    checkpoint = manager.checkpoint()
    position = manager.ledger.position(InstrumentId("BTC-USDT"))
    assert position is not None
    corrupted = replace(checkpoint, initial_positions=(position,))
    with pytest.raises(ValueError, match="does not reconcile"):
        OrderManager.restore(
            manager.ledger,
            make_scheduler_for_test(),
            manager.identity_resolver,
            corrupted,
            fill_model=manager.fill_model,
            cost_engine=manager.cost_engine,
        )

    manager = _new_manager()
    manager._halted = True
    with pytest.raises(RuntimeError, match="OMS is halted"):
        manager.process_next()


def test_oms_lifecycle_and_batch_events_round_trip_through_journal_decoder() -> None:
    manager = _new_manager()
    lifecycle = manager.schedule_lifecycle_event(
        EventType.OMS_ORDER_ACKNOWLEDGED,
        OrderLifecyclePayload("journal-order", "journal-ack"),
        TimestampNs(12),
    )
    batch_ready = manager._build_buy_batch_ready_event("journal-batch", TimestampNs(12))
    registry = manager.scheduler.event_bus.registry
    assert event_from_primitive(event_to_primitive(lifecycle), registry) == lifecycle
    assert event_from_primitive(event_to_primitive(batch_ready), registry) == batch_ready


def test_batch_contract_records_reject_invalid_identities_and_quantities() -> None:
    with pytest.raises(ValueError, match="identity must be nonempty"):
        BuyAffordabilityDecision(
            "", TimestampNs(20), Quantity(Decimal("1")), None, None, "decision"
        )
    with pytest.raises(ValueError, match="either accept a quantity or reject"):
        BuyAffordabilityDecision("order", TimestampNs(20), None, None, None, "decision")
    with pytest.raises(ValueError, match="accepted buy quantity must be positive"):
        BuyAffordabilityDecision(
            "order", TimestampNs(20), Quantity(Decimal("0")), None, None, "decision"
        )
    with pytest.raises(ValueError, match="requires a reason"):
        BuyAffordabilityDecision(
            "order", TimestampNs(20), None, OrderRejectionCode.INSUFFICIENT_CASH, None, "decision"
        )
    with pytest.raises(ValueError, match="batch ID"):
        BatchCashSnapshot("", Money(Decimal("1"), Currency("USDT")))

    batch = _execution_batch((), (), ())
    with pytest.raises(ValueError, match="execution timestamp is invalid"):
        PendingBatchPlan(batch, TimestampNs(21), (), (), (), (), ())
    with pytest.raises(ValueError, match="event IDs must be unique"):
        PendingBatchPlan(batch, TimestampNs(20), (), (), (), (), ("same", "same"))
    with pytest.raises(ValueError, match="order IDs must be unique"):
        PendingBatchPlan(batch, TimestampNs(20), (), (), ("same", "same"), (), ())

    manager = _new_manager()
    with pytest.raises(ValueError, match="account ID"):
        PostExecutionAccountSnapshot(
            "",
            TimestampNs(20),
            manager.ledger.state,
            PortfolioLedger.state_digest(manager.ledger.state),
            None,
            None,
        )
    with pytest.raises(ValueError, match="digest must be SHA-256"):
        PostExecutionAccountSnapshot(
            "account", TimestampNs(20), manager.ledger.state, "short", None, None
        )


def test_batch_result_rejects_inconsistent_provenance_and_currency() -> None:
    manager = _new_manager()
    result = manager.schedule_batch(_execution_batch((), (), ()))
    with pytest.raises(ValueError, match="requires batch and execution provenance"):
        replace(result, batch_id="")
    with pytest.raises(ValueError, match="currencies must match"):
        replace(
            result,
            actual_post_sell_cash=Money(Decimal("10000"), Currency("BTC")),
        )
    with pytest.raises(ValueError, match="snapshot timestamp"):
        replace(
            result,
            post_execution_snapshot=replace(
                result.post_execution_snapshot, timestamp_ns=TimestampNs(19)
            ),
        )


def test_oms_record_and_checkpoint_reject_corrupt_invariants() -> None:
    manager, record = _active_manager()
    negative = object.__new__(Quantity)
    object.__setattr__(negative, "amount", Decimal("-1"))
    with pytest.raises(ValueError, match="nonnegative"):
        replace(
            record,
            accepted_quantity=Quantity(Decimal("1")),
            cumulative_filled_quantity=negative,
            leaves_quantity=Quantity(Decimal("2")),
        )
    with pytest.raises(ValueError, match="pending cancel flag"):
        replace(record, pending_cancel=True)

    manager_with_fill, _ = _manager_with_fill()
    checkpoint = manager_with_fill.checkpoint()
    fill_record = checkpoint.fills[0]
    with pytest.raises(ValueError, match="fill price mismatch"):
        replace(
            fill_record,
            cost_report=replace(fill_record.cost_report, fill_price=Price(Decimal("99"))),
        )
    with pytest.raises(ValueError, match="commission mismatch"):
        replace(
            fill_record,
            cost_report=replace(fill_record.cost_report, commission_amount=Decimal("999")),
        )
    with pytest.raises(ValueError, match="transition IDs must be unique"):
        replace(checkpoint, transitions=(checkpoint.transitions[0], checkpoint.transitions[0]))
    position = manager_with_fill.ledger.position(InstrumentId("BTC-USDT"))
    assert position is not None
    with pytest.raises(ValueError, match="initial positions"):
        replace(checkpoint, initial_positions=(position, position))
    with pytest.raises(ValueError, match="baseline fill IDs"):
        replace(checkpoint, initial_applied_fill_ids=("same", "same"))
    empty_manager = _new_manager()
    result = empty_manager.schedule_batch(_execution_batch((), (), ()))
    with pytest.raises(ValueError, match="completed batch results"):
        replace(checkpoint, completed_batch_results=(result, result))
    pending = SimpleNamespace(batch=SimpleNamespace(batch_id="pending-batch"))
    with pytest.raises(ValueError, match="pending batch plans"):
        replace(checkpoint, pending_batch_plans=(pending, pending))


def test_lifecycle_acknowledgment_is_applied_through_stage4_scheduler() -> None:
    manager = _new_manager()
    record = manager.submit(_intent(), TimestampNs(11))
    event = manager.schedule_lifecycle_event(
        EventType.OMS_ORDER_ACKNOWLEDGED,
        OrderLifecyclePayload(
            str(record.intent.order_id),
            record.intent.idempotency_key or "",
            accepted_quantity="1.5",
        ),
        TimestampNs(12),
    )
    step = manager.process_next(through=TimestampNs(12))
    assert step is not None
    acknowledged = manager.get_order(record.intent.order_id)
    assert acknowledged.state is OrderState.ACKED
    assert acknowledged.accepted_quantity == Quantity(Decimal("1.5"))
    assert manager.transitions[-1].event_id == str(event.event_id)


def test_order_submission_rejects_unresolvable_or_mismatched_instrument() -> None:
    wrong_identity = InstrumentIdentity(
        InstrumentId("ETH-USDT"),
        VenueId("SPOT"),
        "ETH/USDT",
        Currency("ETH"),
        Currency("USDT"),
        "ETHUSDT",
    )
    manager = _new_manager(identity_resolver=lambda _: wrong_identity)
    record = manager.submit(_intent(), TimestampNs(11))
    assert record.rejection_code is OrderRejectionCode.INVALID_INSTRUMENT
    manager = _new_manager(identity_resolver=lambda _: (_ for _ in ()).throw(KeyError("missing")))
    record = manager.submit(_intent(), TimestampNs(11))
    assert record.rejection_code is OrderRejectionCode.INVALID_INSTRUMENT


def test_order_submission_rejects_account_currency_mismatch() -> None:
    wrong_identity = InstrumentIdentity(
        InstrumentId("BTC-USDT"),
        VenueId("SPOT"),
        "BTC/EUR",
        Currency("BTC"),
        Currency("EUR"),
        "BTCEUR",
    )
    manager = _new_manager(identity_resolver=lambda _: wrong_identity)
    record = manager.submit(_intent(), TimestampNs(11))
    assert record.rejection_code is OrderRejectionCode.INVALID_ACCOUNT_CURRENCY


def test_duplicate_internal_and_client_order_id_rules() -> None:
    manager = _new_manager()
    intent = _intent()
    first = manager.submit(intent, TimestampNs(11))
    assert manager.submit(intent, TimestampNs(12)) == first
    with pytest.raises(ValueError, match="reused"):
        manager.submit(replace(intent, proposal_id="d" * 64), TimestampNs(12))
    second_intent = replace(intent, order_id=OrderId("other-order"))
    with pytest.raises(ValueError, match="already in use"):
        manager.submit(second_intent, TimestampNs(11), client_order_id=first.client_order_id)
    with pytest.raises(ValueError, match="nonempty"):
        manager.submit(
            replace(intent, order_id=OrderId("empty-client")), TimestampNs(11), client_order_id=""
        )


def test_order_manager_requires_deterministic_versioned_market_fill_model() -> None:
    class Model:
        model_id = "stochastic"
        model_version = "1"
        deterministic = False
        supported_order_types = (OrderType.MARKET,)

    with pytest.raises(ValueError, match="deterministic"):
        _new_manager(fill_model=Model())

    class MissingIdentityModel:
        model_id = ""
        model_version = "1"
        deterministic = True
        supported_order_types = (OrderType.MARKET,)

    with pytest.raises(ValueError, match="identity and version"):
        _new_manager(fill_model=MissingIdentityModel())

    class LimitOnlyModel:
        model_id = "limit-only"
        model_version = "1"
        deterministic = True
        supported_order_types = (OrderType.LIMIT,)

    with pytest.raises(ValueError, match="market-order baseline"):
        _new_manager(fill_model=LimitOnlyModel())


def test_duplicate_handler_registration_and_unknown_order_fail_closed() -> None:
    manager = _new_manager()
    with pytest.raises(ValueError, match="already registered"):
        OrderManager(
            manager.ledger,
            manager.scheduler,
            lambda _: InstrumentIdentity(
                InstrumentId("BTC-USDT"),
                VenueId("SPOT"),
                "BTC/USDT",
                Currency("BTC"),
                Currency("USDT"),
                "BTCUSDT",
            ),
        )
    with pytest.raises(KeyError, match="unknown order"):
        manager.get_order("missing")


def test_acknowledgment_is_idempotent_and_invalid_state_is_rejected() -> None:
    manager, record = _active_manager()
    count = len(manager.transitions)
    first = manager.acknowledge(record.intent.order_id, TimestampNs(13))
    second = manager.acknowledge(record.intent.order_id, TimestampNs(13))
    assert first == second
    assert len(manager.transitions) == count + 1
    rejected_manager = _new_manager()
    rejected = rejected_manager.submit(_intent(order_type=OrderType.LIMIT), TimestampNs(11))
    with pytest.raises(ValueError, match="only NEW_PENDING"):
        rejected_manager.acknowledge(rejected.intent.order_id, TimestampNs(12))


def test_rejection_is_idempotent_but_conflicting_reason_fails() -> None:
    manager = _new_manager()
    rejected = manager.submit(_intent(order_type=OrderType.LIMIT), TimestampNs(11))
    duplicate = manager.reject(
        rejected.intent.order_id,
        OrderRejectionCode.UNSUPPORTED_ORDER_TYPE,
        rejected.rejection_reason,
        TimestampNs(12),
    )
    assert duplicate == rejected
    with pytest.raises(ValueError, match="conflicting rejection"):
        manager.reject(
            rejected.intent.order_id,
            OrderRejectionCode.INVALID_PROPOSAL,
            "different",
            TimestampNs(13),
        )


def test_cancel_request_and_acknowledgment_validate_lifecycle() -> None:
    manager = _new_manager()
    pending = manager.submit(_intent(), TimestampNs(11))
    with pytest.raises(ValueError, match="invalid order transition"):
        manager.request_cancel(pending.intent.order_id, TimestampNs(12))
    accepted = manager.acknowledge(pending.intent.order_id, TimestampNs(12))
    first = manager.request_cancel(accepted.intent.order_id, TimestampNs(13))
    duplicate = manager.request_cancel(accepted.intent.order_id, TimestampNs(13))
    assert first == duplicate
    manager.acknowledge_cancel(accepted.intent.order_id, TimestampNs(14))
    manager2, record2 = _active_manager()
    with pytest.raises(ValueError, match="no pending cancel"):
        manager2.acknowledge_cancel(record2.intent.order_id, TimestampNs(14))


def test_replacement_validation_and_duplicate_request_rules() -> None:
    manager, record = _active_manager()
    pending = manager.request_replace(
        record.intent.order_id, "client-new", Quantity(Decimal("1")), TimestampNs(13)
    )
    assert (
        manager.request_replace(
            record.intent.order_id, "client-new", Quantity(Decimal("1")), TimestampNs(13)
        )
        == pending
    )
    with pytest.raises(ValueError, match="different replacement"):
        manager.request_replace(
            record.intent.order_id, "client-other", Quantity(Decimal("1")), TimestampNs(14)
        )
    with pytest.raises(ValueError, match="pending request"):
        manager.acknowledge_replace(record.intent.order_id, 2, TimestampNs(15))


def test_replacement_respects_minimum_quantity_and_notional_constraints() -> None:
    manager, record = _active_manager()
    manager._orders[str(record.intent.order_id)] = replace(
        record, intent=replace(record.intent, minimum_quantity=Quantity(Decimal("0.5")))
    )
    with pytest.raises(ValueError, match="minimum quantity"):
        manager.request_replace(
            record.intent.order_id, "client-min-quantity", Quantity(Decimal("0.1")), TimestampNs(13)
        )
    manager2, record2 = _active_manager()
    manager2._orders[str(record2.intent.order_id)] = replace(
        record2, intent=replace(record2.intent, minimum_notional=Decimal("300"))
    )
    with pytest.raises(ValueError, match="minimum notional"):
        manager2.request_replace(
            record2.intent.order_id, "client-min-notional", Quantity(Decimal("1")), TimestampNs(13)
        )


def test_replacement_requires_pinned_decision_reference_price() -> None:
    manager, record = _active_manager()
    manager._orders[str(record.intent.order_id)] = replace(
        record, intent=replace(record.intent, decision_reference_price=None)
    )
    with pytest.raises(ValueError, match="pinned decision reference"):
        manager.request_replace(
            record.intent.order_id, "client-no-reference", Quantity(Decimal("1")), TimestampNs(13)
        )


def test_replacement_rejects_same_client_id_quantity_increase_and_bad_step() -> None:
    manager, record = _active_manager()
    with pytest.raises(ValueError, match="new client"):
        manager.request_replace(
            record.intent.order_id, record.client_order_id, Quantity(Decimal("1")), TimestampNs(13)
        )
    with pytest.raises(ValueError, match="quantity step"):
        manager.request_replace(
            record.intent.order_id, "new-step", Quantity(Decimal("1.05")), TimestampNs(13)
        )
    with pytest.raises(ValueError, match="reductions only"):
        manager.request_replace(
            record.intent.order_id, "new-large", Quantity(Decimal("3")), TimestampNs(13)
        )


def test_pending_replacement_client_id_is_reserved_across_orders() -> None:
    manager, first = _active_manager()
    manager.request_replace(
        first.intent.order_id, "client-reserved", Quantity(Decimal("1")), TimestampNs(13)
    )
    second_intent = replace(_intent(), order_id=OrderId("second-order"))
    second = manager.submit(second_intent, TimestampNs(11))
    manager.acknowledge(second.intent.order_id, TimestampNs(12))
    with pytest.raises(ValueError, match="already in use"):
        manager.request_replace(
            second.intent.order_id, "client-reserved", Quantity(Decimal("1")), TimestampNs(13)
        )


def test_replace_stale_and_duplicate_acknowledgments_do_not_regress() -> None:
    manager, record = _active_manager()
    manager.request_replace(
        record.intent.order_id, "client-new", Quantity(Decimal("1")), TimestampNs(13)
    )
    before = manager.get_order(record.intent.order_id)
    stale = manager.acknowledge_replace(record.intent.order_id, 0, TimestampNs(14))
    assert stale == before
    replaced = manager.acknowledge_replace(record.intent.order_id, 1, TimestampNs(15))
    duplicate = manager.acknowledge_replace(record.intent.order_id, 1, TimestampNs(16))
    assert duplicate == replaced


def test_replacement_rejects_invalid_state_and_duplicate_rejection_is_safe() -> None:
    manager, record = _active_manager()
    manager.request_replace(
        record.intent.order_id, "client-new", Quantity(Decimal("1")), TimestampNs(13)
    )
    rejected = manager.reject_replace(record.intent.order_id, 1, TimestampNs(14))
    duplicate = manager.reject_replace(record.intent.order_id, 1, TimestampNs(15))
    assert duplicate == rejected
    with pytest.raises(ValueError, match="does not match"):
        manager.reject_replace(record.intent.order_id, 2, TimestampNs(16))


def test_expiration_is_idempotent_and_respects_pending_operations() -> None:
    manager, record = _active_manager()
    with pytest.raises(ValueError, match="cannot expire"):
        manager.expire(record.intent.order_id, TimestampNs(19), "missing open")
    expired = manager.expire(record.intent.order_id, TimestampNs(20), "missing open")
    assert manager.expire(record.intent.order_id, TimestampNs(20), "missing open") == expired
    manager2, record2 = _active_manager()
    manager2.request_cancel(record2.intent.order_id, TimestampNs(13))
    with pytest.raises(ValueError, match="pending cancel or replace"):
        manager2.expire(record2.intent.order_id, TimestampNs(20), "missing open")


def test_orphan_and_unknown_recovery_paths_are_explicit() -> None:
    manager, record = _active_manager()
    orphaned = manager.mark_orphaned(record.intent.order_id, TimestampNs(13), "restart gap")
    assert manager.mark_orphaned(record.intent.order_id, TimestampNs(14), "restart gap") == orphaned
    with pytest.raises(ValueError, match="cannot silently accept"):
        manager.reconcile_recovery_state(record.intent.order_id, TimestampNs(15), accepted=False)
    recovered = manager.reconcile_recovery_state(
        record.intent.order_id, TimestampNs(15), accepted=True
    )
    assert recovered.state is OrderState.ACKED
    manager2 = _new_manager()
    pending = manager2.submit(_intent(), TimestampNs(11))
    with pytest.raises(ValueError, match="only accepted"):
        manager2.mark_unknown(pending.intent.order_id, TimestampNs(12), "unknown")
    with pytest.raises(ValueError, match="not in a recovery"):
        manager2.reconcile_recovery_state(pending.intent.order_id, TimestampNs(12), accepted=True)


def test_fill_scheduler_rejects_invalid_order_model_and_event_payloads() -> None:
    manager = _new_manager()
    pending = manager.submit(_intent(), TimestampNs(11))
    with pytest.raises(ValueError, match="only accepted"):
        manager.schedule_fills(
            pending.intent.order_id,
            ExecutionPrice(
                Price(Decimal("100")), TimestampNs(20), DatasetRevisionId("revision-1"), "open"
            ),
        )
    manager.acknowledge(pending.intent.order_id, TimestampNs(12))
    manager._orders[str(pending.intent.order_id)] = replace(
        manager.get_order(pending.intent.order_id),
        intent=replace(
            manager.get_order(pending.intent.order_id).intent, execution_model_id="OTHER"
        ),
    )
    with pytest.raises(ValueError, match="identity differs"):
        manager.schedule_fills(
            pending.intent.order_id,
            ExecutionPrice(
                Price(Decimal("100")), TimestampNs(20), DatasetRevisionId("revision-1"), "open"
            ),
        )
    with pytest.raises(ValueError, match="unsupported"):
        manager._handle_fill_event(
            SimpleNamespace(event_type=EventType.ORDER_CREATED, payload=object())
        )
    with pytest.raises(TypeError, match="invalid payload"):
        manager._handle_fill_event(
            SimpleNamespace(event_type=EventType.SIMULATED_FILL_RECORDED, payload=object())
        )


def test_fill_scheduler_returns_empty_when_no_leaves_remain() -> None:
    manager, record = _active_manager()
    updated = replace(
        record,
        accepted_quantity=Quantity(Decimal("2")),
        cumulative_filled_quantity=Quantity(Decimal("2")),
        leaves_quantity=Quantity(Decimal(0)),
    )
    manager._orders[str(record.intent.order_id)] = updated
    events = manager.schedule_fills(
        record.intent.order_id,
        ExecutionPrice(
            Price(Decimal("100")), TimestampNs(20), DatasetRevisionId("revision-1"), "open"
        ),
    )
    assert events == ()


def _execution_batch(
    sells: tuple[OrderIntent, ...],
    buys: tuple[OrderIntent, ...],
    references: tuple[tuple[InstrumentId, ExecutionPrice], ...],
) -> ExecutionBatch:
    return ExecutionBatch(
        batch_id=sha256(repr((sells, buys, references)).encode()).hexdigest(),
        account_id="account",
        proposal_id="a" * 64,
        decision_timestamp_ns=10,
        execution_timestamp_ns=20,
        dataset_revision_id="revision-1",
        ordered_sell_intents=sells,
        eligible_sell_intents=sells,
        sell_rejections=(),
        original_buy_intents=buys,
        scaled_buy_intents=buys,
        buy_rejections=(),
        execution_price_references=references,
        post_sell_available_cash=Money(Decimal("10000"), Currency("USDT")),
        cash_scaling_factor=Decimal(1),
        original_required_buy_cash=Decimal(0),
        required_buy_cash=Decimal(0),
        residual_cash=Decimal(0),
        execution_config_hash="d" * 64,
        attempted_scaled_buy_quantities=tuple(
            (item.instrument_id, item.requested_quantity.amount) for item in buys
        ),
        discarded_buy_quantities=(),
    )


def _pending_buy_batch(
    *,
    manager: OrderManager | None = None,
    intent: OrderIntent | None = None,
    price: ExecutionPrice | None = None,
    cash: Decimal | None = None,
) -> tuple[OrderManager, OrderRecord, EventEnvelope]:
    manager = manager or _new_manager()
    intent = intent or _intent()
    record = manager.submit(intent, TimestampNs(10))
    manager.acknowledge(record.intent.order_id, TimestampNs(11))
    if cash is not None:
        state = manager.ledger.state
        manager.ledger._state = replace(state, cash=replace(state.cash, available=cash))
    price = price or ExecutionPrice(
        Price(Decimal("100")), TimestampNs(20), DatasetRevisionId("revision-1"), "pending-buy-open"
    )
    batch = _execution_batch((), (intent,), ((intent.instrument_id, price),))
    order_id = str(record.intent.order_id)
    manager._pending_batch_plans[batch.batch_id] = PendingBatchPlan(
        batch, TimestampNs(20), (), (order_id,), (order_id,), ((intent.instrument_id, price),), ()
    )
    return manager, record, manager._build_buy_batch_ready_event(batch.batch_id, TimestampNs(20))


def test_schedule_batch_orders_sells_before_buys() -> None:
    btc = InstrumentIdentity(
        InstrumentId("BTC-USDT"),
        VenueId("SPOT"),
        "BTC/USDT",
        Currency("BTC"),
        Currency("USDT"),
        "BTCUSDT",
    )
    eth = InstrumentIdentity(
        InstrumentId("ETH-USDT"),
        VenueId("SPOT"),
        "ETH/USDT",
        Currency("ETH"),
        Currency("USDT"),
        "ETHUSDT",
    )
    manager = _new_manager(
        identity_resolver=lambda instrument: btc if instrument == btc.instrument_id else eth
    )
    seed = replace(
        _intent(),
        order_id=OrderId("seed-eth"),
        instrument_id=InstrumentId("ETH-USDT"),
        decision_ts_ns=TimestampNs(2),
        eligible_execution_timestamp_ns=TimestampNs(5),
        decision_reference_price=Price(Decimal("50")),
        idempotency_key="d" * 64,
    )
    manager.submit(seed, TimestampNs(2))
    manager.acknowledge(seed.order_id, TimestampNs(3))
    manager.schedule_fills(
        seed.order_id,
        ExecutionPrice(
            Price(Decimal("50")), TimestampNs(5), DatasetRevisionId("revision-1"), "eth-seed-open"
        ),
    )
    manager.process_next()

    sell = replace(
        _intent(),
        order_id=OrderId("sell-eth"),
        instrument_id=InstrumentId("ETH-USDT"),
        side=OrderSide.SELL,
        decision_reference_price=Price(Decimal("50")),
        idempotency_key="e" * 64,
    )
    buy = replace(_intent(), order_id=OrderId("buy-btc"), idempotency_key="f" * 64)
    price_btc = ExecutionPrice(
        Price(Decimal("100")), TimestampNs(20), DatasetRevisionId("revision-1"), "btc-open"
    )
    price_eth = ExecutionPrice(
        Price(Decimal("50")), TimestampNs(20), DatasetRevisionId("revision-1"), "eth-open"
    )
    batch = _execution_batch(
        (sell,),
        (buy,),
        ((InstrumentId("BTC-USDT"), price_btc), (InstrumentId("ETH-USDT"), price_eth)),
    )
    result = manager.schedule_batch(batch)
    assert [event.event_type for event in result.events] == [
        EventType.SIMULATED_FILL_RECORDED,
        EventType.OMS_BUY_BATCH_READY,
        EventType.SIMULATED_FILL_RECORDED,
    ]
    assert [event.source_priority for event in result.events] == [0, 1, 2]
    assert manager.get_order(sell.order_id).state is OrderState.FILLED
    assert manager.get_order(buy.order_id).state is OrderState.FILLED
    assert result.actual_post_sell_cash.amount > result.planned_post_sell_cash.amount - Decimal("1")
    assert result.reconciliation.reconciled
    assert (
        result.post_execution_snapshot.ledger_state.ledger_sequence
        == manager.ledger.state.ledger_sequence
    )


def test_batch_buy_affordability_is_proportional_and_cash_safe() -> None:
    manager = _new_manager()
    first = replace(
        _intent(),
        order_id=OrderId("batch-buy-1"),
        requested_quantity=Quantity(Decimal("80")),
        idempotency_key="1" * 64,
    )
    second = replace(
        _intent(),
        order_id=OrderId("batch-buy-2"),
        requested_quantity=Quantity(Decimal("80")),
        idempotency_key="2" * 64,
    )
    price = ExecutionPrice(
        Price(Decimal("100")), TimestampNs(20), DatasetRevisionId("revision-1"), "btc-open"
    )
    batch = _execution_batch((), (first, second), ((InstrumentId("BTC-USDT"), price),))
    result = manager.schedule_batch(batch)
    accepted = [quantity.amount for _, quantity in result.accepted_buy_quantities]
    assert len(accepted) == 2
    assert all(quantity > 0 for quantity in accepted)
    assert sum(accepted) < Decimal("160")
    assert manager.ledger.available_cash.amount >= 0
    assert all(
        manager.get_order(item.order_id).state is OrderState.FILLED for item in (first, second)
    )
    assert result.actual_post_sell_cash == Money(Decimal("10000"), Currency("USDT"))
    assert result.reconciliation.reconciled


def test_batch_buy_sizing_uses_original_targets_not_stale_planned_scaling() -> None:
    manager = _new_manager()
    first = replace(
        _intent(),
        order_id=OrderId("batch-original-1"),
        requested_quantity=Quantity(Decimal("80")),
    )
    second = replace(
        _intent(),
        order_id=OrderId("batch-original-2"),
        requested_quantity=Quantity(Decimal("80")),
        idempotency_key="d" * 64,
    )
    price = ExecutionPrice(
        Price(Decimal("100")), TimestampNs(20), DatasetRevisionId("revision-1"), "btc-open"
    )
    batch = _execution_batch((), (first, second), ((InstrumentId("BTC-USDT"), price),))
    batch = replace(
        batch,
        post_sell_available_cash=Money(Decimal("1000"), Currency("USDT")),
        scaled_buy_intents=tuple(
            replace(item, requested_quantity=Quantity(Decimal("10")))
            for item in batch.scaled_buy_intents
        ),
    )
    result = manager.schedule_batch(batch)
    accepted = [quantity.amount for _, quantity in result.accepted_buy_quantities]
    assert all(quantity > Decimal("10") for quantity in accepted)
    assert sum(accepted) < Decimal("160")
    assert result.actual_post_sell_cash == Money(Decimal("10000"), Currency("USDT"))
    assert result.reconciliation.reconciled


def test_schedule_batch_rejects_missing_and_wrong_boundary_price_references() -> None:
    manager = _new_manager()
    intent = _intent()
    batch = _execution_batch((), (intent,), ())
    with pytest.raises(ValueError, match="missing a required open-price reference"):
        manager.schedule_batch(batch)
    wrong = ExecutionPrice(
        Price(Decimal("100")), TimestampNs(21), DatasetRevisionId("revision-1"), "wrong-open"
    )
    batch = _execution_batch((), (intent,), ((InstrumentId("BTC-USDT"), wrong),))
    with pytest.raises(ValueError, match="not at the exact batch boundary"):
        manager.schedule_batch(batch)


def test_commit_dispatch_rejects_malformed_oms_transition_payload() -> None:
    manager = _new_manager()
    proposal = SimpleNamespace(transition_type="APPLY_SIMULATED_FILL", payload=object())
    result = SimpleNamespace(handler_results=(SimpleNamespace(transitions=(proposal,)),))
    with pytest.raises(TypeError, match="source event"):
        manager.commit_dispatch(result)
    ignored = SimpleNamespace(
        handler_results=(
            SimpleNamespace(
                transitions=(SimpleNamespace(transition_type="OTHER", payload=object()),)
            ),
        )
    )
    manager.commit_dispatch(ignored)
    assert manager.process_next() is None


def test_restore_rejects_checkpoint_fill_not_present_in_ledger() -> None:
    manager, _ = _manager_with_fill()
    checkpoint = manager.checkpoint()
    empty_manager = _new_manager()
    with pytest.raises(ValueError, match="does not reconcile"):
        OrderManager.restore(
            empty_manager.ledger,
            make_scheduler_for_test(),
            lambda _: InstrumentIdentity(
                InstrumentId("BTC-USDT"),
                VenueId("SPOT"),
                "BTC/USDT",
                Currency("BTC"),
                Currency("USDT"),
                "BTCUSDT",
            ),
            checkpoint,
        )


def make_scheduler_for_test():
    registry = build_default_event_registry()
    return EventScheduler(EventBus(registry), EventQueue(registry))


def test_reconciliation_reports_missing_ledger_fill_and_inventory_difference() -> None:
    manager, _ = _manager_with_fill()
    empty_ledger = PortfolioLedger(
        PortfolioAccount(
            "account",
            Currency("USDT"),
            Money(Decimal("10000"), Currency("USDT")),
            TimestampNs(1),
            sha256(b"cfg").hexdigest(),
        )
    )
    manager.ledger = empty_ledger
    report = reconcile_oms(manager, empty_ledger)
    assert not report.reconciled
    assert report.missing_ledger_fill_ids
    assert report.inventory_differences


def test_order_transition_timestamp_cannot_move_backwards() -> None:
    manager, record = _active_manager()
    with pytest.raises(ValueError, match="cannot move backwards"):
        manager.request_cancel(record.intent.order_id, TimestampNs(11))


def _pending_fill_event(manager: OrderManager):
    record = manager.get_order("contract-order")
    price = ExecutionPrice(
        Price(Decimal("100")), TimestampNs(20), DatasetRevisionId("revision-1"), "open-20"
    )
    return manager.schedule_fills(record.intent.order_id, price)[0]


def test_duplicate_fill_event_after_filled_state_is_exactly_once() -> None:
    manager, record = _active_manager()
    event = _pending_fill_event(manager)
    manager.process_next()
    manager._apply_fill_event(event)
    assert manager.get_order(record.intent.order_id).state is OrderState.FILLED
    assert len(manager.fills) == 1
    assert len(manager.ledger.state.applied_fills) == 1


def test_conflicting_replay_of_existing_fill_id_is_rejected() -> None:
    manager, _ = _active_manager()
    event = _pending_fill_event(manager)
    manager.process_next()
    conflict = replace(event, payload=replace(event.payload, fill_price="101"))
    with pytest.raises(ValueError, match="conflicting content"):
        manager._apply_fill_event(conflict)


def test_duplicate_fill_id_with_changed_market_provenance_is_rejected() -> None:
    manager, _ = _active_manager()
    event = _pending_fill_event(manager)
    manager.process_next()
    changed = replace(
        event, payload=replace(event.payload, market_data_event_id="different-open-event")
    )
    with pytest.raises(ValueError, match="conflicting content or provenance"):
        manager._apply_fill_event(changed)


def test_fill_older_than_current_order_state_is_not_applied() -> None:
    manager, record = _active_manager()
    event = _pending_fill_event(manager)
    manager.request_cancel(record.intent.order_id, TimestampNs(21))
    with pytest.raises(ValueError, match="process lifecycle events chronologically"):
        manager._apply_fill_event(event)
    assert manager.fills == ()


def test_terminal_order_cannot_receive_a_new_fill() -> None:
    manager, record = _active_manager()
    event = _pending_fill_event(manager)
    manager.request_cancel(record.intent.order_id, TimestampNs(13))
    manager.acknowledge_cancel(record.intent.order_id, TimestampNs(14))
    with pytest.raises(ValueError, match="terminal or recovery-state"):
        manager._apply_fill_event(event)


@pytest.mark.parametrize(
    "payload_changes, message",
    [
        ({"order_id": "unknown-order"}, "unknown order"),
        ({"instrument_id": "ETH-USDT"}, "instrument differs"),
        ({"side": "SELL"}, "side differs"),
        ({"execution_timestamp_ns": 21}, "exact eligible"),
        ({"dataset_revision_id": "other-revision"}, "dataset revision"),
        ({"execution_model_id": "OTHER"}, "execution model identity"),
        ({"execution_model_version": "2.0.0"}, "execution model identity"),
        ({"fill_quantity": "3"}, "exceeds accepted order leaves"),
        ({"fill_price": "101"}, "deterministic cost model"),
        ({"commission": "1"}, "deterministic cost model"),
        ({"commission_currency": "USD"}, "commission currency"),
    ],
)
def test_fill_event_rejects_conflicting_provenance_and_economics(payload_changes, message) -> None:
    manager, _ = _active_manager()
    event = _pending_fill_event(manager)
    bad_event = replace(event, payload=replace(event.payload, **payload_changes))
    with pytest.raises((ValueError, KeyError), match=message):
        manager._apply_fill_event(bad_event)
    assert manager.fills == ()


def test_fill_event_must_carry_originating_order_idempotency_key() -> None:
    manager, _ = _active_manager()
    event = _pending_fill_event(manager)
    bad_event = replace(
        event, payload=replace(event.payload, idempotency_key="different-order-key")
    )
    with pytest.raises(ValueError, match="idempotency key differs"):
        manager._apply_fill_event(bad_event)


def test_fill_event_rejects_ingestion_and_barrier_timestamp_mismatch() -> None:
    manager, _ = _active_manager()
    event = _pending_fill_event(manager)
    with pytest.raises(ValueError, match="ingestion timestamps"):
        manager._apply_fill_event(replace(event, ingest_ts_ns=TimestampNs(19)))
    with pytest.raises(ValueError, match="exact execution timestamp"):
        manager._apply_fill_event(replace(event, barrier_ts_ns=TimestampNs(21)))


def test_fill_event_rejects_wrong_payload_type_and_unknown_order() -> None:
    manager, _ = _active_manager()
    event = _pending_fill_event(manager)
    with pytest.raises(TypeError, match="payload is invalid"):
        manager._apply_fill_event(replace(event, payload=object()))
    with pytest.raises(KeyError, match="unknown order"):
        manager._apply_fill_event(
            replace(event, payload=replace(event.payload, order_id="unknown-order"))
        )


def test_partial_replace_ack_and_rejection_preserve_cumulative_fills() -> None:
    partial_model = DeterministicPartialFillModel((Decimal("0.5"),))
    manager, record = _active_manager(fill_model=partial_model)
    price = ExecutionPrice(
        Price(Decimal("100")), TimestampNs(20), DatasetRevisionId("revision-1"), "open-20"
    )
    manager.request_replace(
        record.intent.order_id, "client-partial", Quantity(Decimal("1")), TimestampNs(13)
    )
    manager.schedule_fills(record.intent.order_id, price)
    manager.process_next()
    partial = manager.get_order(record.intent.order_id)
    assert partial.state is OrderState.REPLACE_PENDING
    assert partial.cumulative_filled_quantity.amount == Decimal("0.5")
    replaced = manager.acknowledge_replace(record.intent.order_id, 1, TimestampNs(21))
    assert replaced.state is OrderState.PARTIALLY_FILLED
    assert replaced.accepted_quantity.amount == Decimal("1.5")
    assert replaced.leaves_quantity.amount == Decimal("1")


def test_partial_replace_rejection_restores_partially_filled_state() -> None:
    partial_model = DeterministicPartialFillModel((Decimal("0.5"),))
    manager, record = _active_manager(fill_model=partial_model)
    manager.request_replace(
        record.intent.order_id, "client-partial", Quantity(Decimal("1")), TimestampNs(13)
    )
    price = ExecutionPrice(
        Price(Decimal("100")), TimestampNs(20), DatasetRevisionId("revision-1"), "open-20"
    )
    manager.schedule_fills(record.intent.order_id, price)
    manager.process_next()
    rejected = manager.reject_replace(record.intent.order_id, 1, TimestampNs(21))
    assert rejected.state is OrderState.PARTIALLY_FILLED
    assert rejected.cumulative_filled_quantity.amount == Decimal("0.5")
    assert rejected.leaves_quantity.amount == Decimal("1.5")


def test_partial_recovery_returns_to_partially_filled_state() -> None:
    partial_model = DeterministicPartialFillModel((Decimal("0.5"),))
    manager, record = _active_manager(fill_model=partial_model)
    price = ExecutionPrice(
        Price(Decimal("100")), TimestampNs(20), DatasetRevisionId("revision-1"), "open-20"
    )
    manager.schedule_fills(record.intent.order_id, price)
    manager.process_next()
    manager.mark_orphaned(record.intent.order_id, TimestampNs(21), "checkpoint mismatch")
    recovered = manager.reconcile_recovery_state(
        record.intent.order_id, TimestampNs(22), accepted=True
    )
    assert recovered.state is OrderState.PARTIALLY_FILLED
    assert recovered.cumulative_filled_quantity.amount == Decimal("0.5")


def test_partial_recovery_transition_table_is_explicit() -> None:
    assert (
        OrderStateMachine.transition(
            OrderState.UNKNOWN_RECONCILE, LifecycleEvent.RECONCILED_PARTIAL
        )
        is OrderState.PARTIALLY_FILLED
    )
    assert (
        OrderStateMachine.transition(OrderState.REPLACE_PENDING, LifecycleEvent.REPLACE_ACK_PARTIAL)
        is OrderState.PARTIALLY_FILLED
    )
    assert (
        OrderStateMachine.transition(
            OrderState.REPLACE_PENDING, LifecycleEvent.REPLACE_REJECT_PARTIAL
        )
        is OrderState.PARTIALLY_FILLED
    )


def test_expiration_helper_skips_pending_and_unresolved_orders() -> None:
    from momentum_research_lab.execution.oms.expiration import expire_unfilled_orders

    manager, record = _active_manager()
    manager._orders[str(record.intent.order_id)] = replace(
        record, intent=replace(record.intent, eligible_execution_timestamp_ns=None)
    )
    assert expire_unfilled_orders(manager, TimestampNs(20)) == ()
    manager2, record2 = _active_manager()
    manager2.request_cancel(record2.intent.order_id, TimestampNs(13))
    assert expire_unfilled_orders(manager2, TimestampNs(20)) == ()
    manager3, record3 = _active_manager()
    manager3.request_replace(
        record3.intent.order_id, "client-new", Quantity(Decimal("1")), TimestampNs(13)
    )
    assert expire_unfilled_orders(manager3, TimestampNs(20)) == ()


def test_mark_unknown_from_accepted_order_and_recover() -> None:
    manager, record = _active_manager()
    unknown = manager.mark_unknown(
        record.intent.order_id, TimestampNs(13), "exchange state unknown"
    )
    assert unknown.state is OrderState.UNKNOWN_RECONCILE
    assert manager.mark_unknown(record.intent.order_id, TimestampNs(14), "duplicate") == unknown
    recovered = manager.reconcile_recovery_state(
        record.intent.order_id, TimestampNs(15), accepted=True
    )
    assert recovered.state is OrderState.ACKED


def test_replace_is_blocked_while_cancel_is_pending() -> None:
    manager, record = _active_manager()
    manager.request_cancel(record.intent.order_id, TimestampNs(13))
    with pytest.raises(ValueError, match="cancellation is pending"):
        manager.request_replace(
            record.intent.order_id, "client-new", Quantity(Decimal("1")), TimestampNs(14)
        )


def test_expiration_rejects_pending_replacement_explicitly() -> None:
    manager, record = _active_manager()
    manager.request_replace(
        record.intent.order_id, "client-new", Quantity(Decimal("1")), TimestampNs(13)
    )
    with pytest.raises(ValueError, match="pending cancel or replace"):
        manager.expire(record.intent.order_id, TimestampNs(20), "missing open")


def test_schedule_fills_rejects_identity_and_account_currency_drift() -> None:
    current = InstrumentIdentity(
        InstrumentId("BTC-USDT"),
        VenueId("SPOT"),
        "BTC/USDT",
        Currency("BTC"),
        Currency("USDT"),
        "BTCUSDT",
    )
    selected = {"identity": current}
    manager, record = _active_manager(identity_resolver=lambda _: selected["identity"])
    selected["identity"] = InstrumentIdentity(
        InstrumentId("ETH-USDT"),
        VenueId("SPOT"),
        "ETH/USDT",
        Currency("ETH"),
        Currency("USDT"),
        "ETHUSDT",
    )
    price = ExecutionPrice(
        Price(Decimal("100")), TimestampNs(20), DatasetRevisionId("revision-1"), "open"
    )
    with pytest.raises(ValueError, match="identity does not match"):
        manager.schedule_fills(record.intent.order_id, price)
    selected["identity"] = InstrumentIdentity(
        InstrumentId("BTC-USDT"),
        VenueId("SPOT"),
        "BTC/EUR",
        Currency("BTC"),
        Currency("EUR"),
        "BTCEUR",
    )
    with pytest.raises(ValueError, match="account currency"):
        manager.schedule_fills(record.intent.order_id, price)


def test_schedule_batch_records_orders_rejected_by_oms_validation() -> None:
    manager = _new_manager()
    intent = _intent(order_type=OrderType.LIMIT)
    price = ExecutionPrice(
        Price(Decimal("100")), TimestampNs(20), DatasetRevisionId("revision-1"), "open"
    )
    batch = _execution_batch((), (intent,), ((InstrumentId("BTC-USDT"), price),))
    result = manager.schedule_batch(batch)
    rejected = manager.get_order(intent.order_id)
    assert rejected.state is OrderState.REJECTED
    assert rejected.rejection_code is OrderRejectionCode.UNSUPPORTED_ORDER_TYPE
    assert result.order_reports[0].target_deviation_quantity == intent.requested_quantity


def test_schedule_batch_rejects_dataset_revision_mismatch() -> None:
    manager = _new_manager()
    intent = _intent()
    wrong_revision = ExecutionPrice(
        Price(Decimal("100")), TimestampNs(20), DatasetRevisionId("other-revision"), "open"
    )
    batch = _execution_batch((), (intent,), ((InstrumentId("BTC-USDT"), wrong_revision),))
    with pytest.raises(ValueError, match="revision differs"):
        manager.schedule_batch(batch)


def test_reconciliation_detects_conflicting_fill_digest() -> None:
    manager, fill_record = _manager_with_fill()
    conflicting_ledger = PortfolioLedger(manager.ledger.account)
    conflicting_fill = replace(fill_record.fill, fill_price=Price(Decimal("101")))
    conflicting_ledger.apply_fill(
        conflicting_fill,
        InstrumentIdentity(
            InstrumentId("BTC-USDT"),
            VenueId("SPOT"),
            "BTC/USDT",
            Currency("BTC"),
            Currency("USDT"),
            "BTCUSDT",
        ),
        source_reference="test-conflicting-fill",
        event_id="conflicting-event",
    )
    manager.ledger = conflicting_ledger
    report = reconcile_oms(manager, conflicting_ledger)
    assert report.conflicting_ledger_fill_ids == (str(fill_record.fill.fill_id),)
    assert not report.reconciled


def test_reconciliation_detects_order_quantity_and_extra_inventory_differences() -> None:
    manager, fill_record = _manager_with_fill()
    record = manager.get_order(fill_record.fill.order_id)
    manager._orders[str(record.intent.order_id)] = replace(
        record,
        accepted_quantity=Quantity(Decimal("1")),
        cumulative_filled_quantity=Quantity(Decimal("1")),
        leaves_quantity=Quantity(Decimal(0)),
    )
    report = reconcile_oms(manager, manager.ledger)
    assert report.order_quantity_differences
    extra_ledger = PortfolioLedger(manager.ledger.account)
    extra_ledger.apply_fill(
        fill_record.fill,
        InstrumentIdentity(
            InstrumentId("BTC-USDT"),
            VenueId("SPOT"),
            "BTC/USDT",
            Currency("BTC"),
            Currency("USDT"),
            "BTCUSDT",
        ),
        source_reference="test-original-fill",
        event_id="original-fill-event",
    )
    extra_fill = replace(
        fill_record.fill,
        fill_id=FillId("extra-fill"),
        order_id=OrderId("external-order"),
        fill_quantity=Quantity(Decimal("1")),
    )
    extra_ledger.apply_fill(
        extra_fill,
        InstrumentIdentity(
            InstrumentId("BTC-USDT"),
            VenueId("SPOT"),
            "BTC/USDT",
            Currency("BTC"),
            Currency("USDT"),
            "BTCUSDT",
        ),
        source_reference="test-extra-fill",
        event_id="extra-fill-event",
    )
    manager.ledger = extra_ledger
    inventory_report = reconcile_oms(manager, extra_ledger)
    assert inventory_report.inventory_differences
    assert inventory_report.untracked_ledger_fill_ids == ("extra-fill",)


def test_fill_quantity_step_and_minimum_constraints_reject_without_booking() -> None:
    manager, record = _active_manager()
    manager._orders[str(record.intent.order_id)] = replace(
        record, intent=replace(record.intent, quantity_step=Quantity(Decimal("0.3")))
    )
    price = ExecutionPrice(
        Price(Decimal("100")), TimestampNs(20), DatasetRevisionId("revision-1"), "open-20"
    )
    manager.schedule_fills(record.intent.order_id, price)[0]
    manager.process_next()
    updated = manager.get_order(record.intent.order_id)
    assert updated.state is OrderState.REJECTED
    assert updated.rejection_code is OrderRejectionCode.INVALID_QUANTITY_STEP
    assert manager.ledger.state.applied_fills == ()


def test_fill_minimum_quantity_and_notional_rejections_are_explicit() -> None:
    small_model = DeterministicPartialFillModel((Decimal("0.1"),))
    manager, record = _active_manager(fill_model=small_model)
    manager._orders[str(record.intent.order_id)] = replace(
        record, intent=replace(record.intent, minimum_quantity=Quantity(Decimal("0.5")))
    )
    price = ExecutionPrice(
        Price(Decimal("100")), TimestampNs(20), DatasetRevisionId("revision-1"), "open-20"
    )
    manager.schedule_fills(record.intent.order_id, price)
    manager.process_next()
    assert (
        manager.get_order(record.intent.order_id).rejection_code
        is OrderRejectionCode.BELOW_MINIMUM_QUANTITY
    )
    manager2, record2 = _active_manager()
    manager2._orders[str(record2.intent.order_id)] = replace(
        record2, intent=replace(record2.intent, minimum_notional=Decimal("300"))
    )
    manager2.schedule_fills(record2.intent.order_id, price)
    manager2.process_next()
    assert (
        manager2.get_order(record2.intent.order_id).rejection_code
        is OrderRejectionCode.BELOW_MINIMUM_NOTIONAL
    )


def test_partial_fill_then_invalid_remainder_cancels_only_leaves() -> None:
    model = DeterministicPartialFillModel((Decimal("0.5"), Decimal("0.5")))
    manager, record = _active_manager(fill_model=model)
    price = ExecutionPrice(
        Price(Decimal("100")), TimestampNs(20), DatasetRevisionId("revision-1"), "open-20"
    )
    manager.schedule_fills(record.intent.order_id, price)
    manager.process_next()
    partial = manager.get_order(record.intent.order_id)
    manager._orders[str(record.intent.order_id)] = replace(
        partial, intent=replace(partial.intent, minimum_notional=Decimal("300"))
    )
    manager.process_next()
    canceled = manager.get_order(record.intent.order_id)
    assert canceled.state is OrderState.CANCELED
    assert canceled.cumulative_filled_quantity.amount == Decimal("0.5")
    assert canceled.leaves_quantity.amount == 0
    assert canceled.rejection_code is OrderRejectionCode.BELOW_MINIMUM_NOTIONAL


def test_order_manager_checkpoint_contains_deterministic_transition_digests() -> None:
    manager, record = _active_manager()
    manager.request_cancel(record.intent.order_id, TimestampNs(13))
    checkpoint = manager.checkpoint()
    assert checkpoint.event_digests
    assert tuple(sorted(checkpoint.event_digests)) == checkpoint.event_digests


def test_transition_event_id_is_idempotent_and_conflicts_are_rejected() -> None:
    manager, record = _active_manager()
    before = len(manager.transitions)
    args = (
        record,
        record.state,
        LifecycleEvent.VALIDATED,
        record.state,
        TimestampNs(13),
        Decimal(0),
        Decimal(0),
        Decimal("2"),
        Decimal("2"),
        "audit event",
        "fixed-event-id",
    )
    manager._append_transition(*args)
    manager._append_transition(*args)
    assert len(manager.transitions) == before + 1
    conflicting = args[:-2] + ("different reason", "fixed-event-id")
    with pytest.raises(ValueError, match="conflicting content"):
        manager._append_transition(*conflicting)


def test_replay_finishes_oms_commit_when_ledger_fill_was_already_applied() -> None:
    manager, record = _active_manager()
    event = _pending_fill_event(manager)
    payload = event.payload
    fill = Fill(
        FillId(payload.fill_id),
        OrderId(payload.order_id),
        InstrumentId(payload.instrument_id),
        OrderSide(payload.side),
        Quantity(Decimal(payload.fill_quantity)),
        Price(Decimal(payload.fill_price)),
        Decimal(payload.commission),
        Currency(payload.commission_currency),
        TimestampNs(payload.execution_timestamp_ns),
        LiquidityFlag(payload.liquidity_flag),
    )
    identity = InstrumentIdentity(
        InstrumentId("BTC-USDT"),
        VenueId("SPOT"),
        "BTC/USDT",
        Currency("BTC"),
        Currency("USDT"),
        "BTCUSDT",
    )
    manager.ledger.apply_fill(
        fill, identity, source_reference="precommitted-crash-recovery", event_id=str(event.event_id)
    )
    sequence_before = manager.ledger.state.ledger_sequence
    manager.process_next()
    assert manager.ledger.state.ledger_sequence == sequence_before
    assert manager.get_order(record.intent.order_id).state is OrderState.FILLED
    assert len(manager.fills) == 1


def test_fill_model_context_rejects_missing_eligible_time_and_revision() -> None:
    record = _pending_record()
    price = ExecutionPrice(
        Price(Decimal("100")), TimestampNs(20), DatasetRevisionId("revision-1"), "open"
    )
    with pytest.raises(ValueError, match="no eligible execution timestamp"):
        FillModelContext(
            replace(record, intent=replace(record.intent, eligible_execution_timestamp_ns=None)),
            price,
        )
    with pytest.raises(ValueError, match="dataset revision"):
        FillModelContext(
            replace(record, intent=replace(record.intent, dataset_revision_id=None)),
            price,
        )


def test_fill_slice_rejects_boolean_ordinal() -> None:
    with pytest.raises(ValueError, match="ordinal"):
        FillSlice(Quantity(Decimal("1")), True)


def test_fill_commit_rejects_ledger_digest_conflict_after_prevalidation() -> None:
    manager, _ = _active_manager()
    event = _pending_fill_event(manager)
    payload = event.payload
    conflicting_fill = Fill(
        FillId(payload.fill_id),
        OrderId(payload.order_id),
        InstrumentId(payload.instrument_id),
        OrderSide(payload.side),
        Quantity(Decimal(payload.fill_quantity)),
        Price(Decimal(payload.fill_price)),
        Decimal(payload.commission) + Decimal("0.01"),
        Currency(payload.commission_currency),
        TimestampNs(payload.execution_timestamp_ns),
        LiquidityFlag(payload.liquidity_flag),
    )
    identity = InstrumentIdentity(
        InstrumentId("BTC-USDT"),
        VenueId("SPOT"),
        "BTC/USDT",
        Currency("BTC"),
        Currency("USDT"),
        "BTCUSDT",
    )
    manager.ledger.apply_fill(
        conflicting_fill,
        identity,
        source_reference="conflicting-precommit",
        event_id="conflicting-precommit-event",
    )
    with pytest.raises(ValueError, match="ledger contains conflicting content"):
        manager._apply_fill_event(event)
    assert manager.fills == ()


def test_fill_commit_rejects_instrument_identity_drift_after_scheduling() -> None:
    correct = InstrumentIdentity(
        InstrumentId("BTC-USDT"),
        VenueId("SPOT"),
        "BTC/USDT",
        Currency("BTC"),
        Currency("USDT"),
        "BTCUSDT",
    )
    selected = {"identity": correct}
    manager, _ = _active_manager(identity_resolver=lambda _: selected["identity"])
    event = _pending_fill_event(manager)
    selected["identity"] = InstrumentIdentity(
        InstrumentId("ETH-USDT"),
        VenueId("SPOT"),
        "ETH/USDT",
        Currency("ETH"),
        Currency("USDT"),
        "ETHUSDT",
    )
    with pytest.raises(ValueError, match="not canonical"):
        manager._apply_fill_event(event)


def test_fill_commit_rejects_account_currency_drift_after_scheduling() -> None:
    correct = InstrumentIdentity(
        InstrumentId("BTC-USDT"),
        VenueId("SPOT"),
        "BTC/USDT",
        Currency("BTC"),
        Currency("USDT"),
        "BTCUSDT",
    )
    selected = {"identity": correct}
    manager, _ = _active_manager(identity_resolver=lambda _: selected["identity"])
    event = _pending_fill_event(manager)
    selected["identity"] = InstrumentIdentity(
        InstrumentId("BTC-USDT"),
        VenueId("SPOT"),
        "BTC/EUR",
        Currency("BTC"),
        Currency("EUR"),
        "BTCEUR",
    )
    with pytest.raises(ValueError, match="account"):
        manager._apply_fill_event(event)


def test_fill_commit_rejects_missing_barrier_timestamp() -> None:
    manager, _ = _active_manager()
    event = _pending_fill_event(manager)
    with pytest.raises(ValueError, match="exact execution timestamp"):
        manager._apply_fill_event(replace(event, barrier_ts_ns=None))


def test_order_record_rejects_corrupt_pending_flags_and_sequences() -> None:
    with pytest.raises(ValueError, match="nonnegative integer"):
        replace(_pending_record(), replacement_sequence=-1)
    with pytest.raises(ValueError, match="boolean"):
        replace(_pending_record(), pending_cancel=1)
    with pytest.raises(ValueError, match="CANCEL_PENDING"):
        replace(_pending_record(), state=OrderState.CANCEL_PENDING)
    with pytest.raises(ValueError, match="REPLACE_PENDING"):
        replace(_pending_record(), state=OrderState.REPLACE_PENDING)
    with pytest.raises(ValueError, match="cannot both be pending"):
        replace(
            _pending_record(),
            state=OrderState.CANCEL_PENDING,
            pending_cancel=True,
            pending_replacement=PendingReplacement(
                "new-client", 1, Quantity(Decimal("1")), TimestampNs(12)
            ),
        )
    with pytest.raises(ValueError, match="nonempty strings"):
        replace(_pending_record(), fill_ids=("",))


def test_checkpoint_and_transition_versions_reject_boolean_values() -> None:
    manager, _ = _manager_with_fill()
    checkpoint = manager.checkpoint()
    with pytest.raises(ValueError, match="schema"):
        replace(checkpoint, schema_version=True)
    with pytest.raises(ValueError, match="unsupported"):
        replace(_valid_transition(), transition_version=True)


def test_lifecycle_acknowledgment_runs_through_stage4_event_scheduler() -> None:
    manager = _new_manager()
    record = manager.submit(_intent(), TimestampNs(11))
    payload = OrderLifecyclePayload(
        str(record.intent.order_id), "ack-event-1", accepted_quantity="1"
    )
    event = manager.schedule_lifecycle_event(
        EventType.OMS_ORDER_ACKNOWLEDGED, payload, TimestampNs(12)
    )
    duplicate = manager.schedule_lifecycle_event(
        EventType.OMS_ORDER_ACKNOWLEDGED, payload, TimestampNs(12)
    )
    assert duplicate.event_id == event.event_id
    step = manager.process_next()
    assert step is not None
    updated = manager.get_order(record.intent.order_id)
    assert updated.state is OrderState.ACKED
    assert updated.accepted_quantity.amount == Decimal("1")
    assert manager.process_next() is None


def test_cancel_request_and_acknowledgment_are_idempotent_stage4_events() -> None:
    manager, record = _active_manager()
    request = OrderLifecyclePayload(str(record.intent.order_id), "cancel-request-1")
    acknowledgment = OrderLifecyclePayload(str(record.intent.order_id), "cancel-ack-1")
    manager.schedule_lifecycle_event(EventType.ORDER_CANCEL_REQUESTED, request, TimestampNs(13))
    manager.schedule_lifecycle_event(
        EventType.OMS_ORDER_CANCEL_ACKNOWLEDGED, acknowledgment, TimestampNs(14)
    )
    manager.process_next()
    manager.process_next()
    assert manager.get_order(record.intent.order_id).state is OrderState.CANCELED
    manager.schedule_lifecycle_event(
        EventType.OMS_ORDER_CANCEL_ACKNOWLEDGED, acknowledgment, TimestampNs(14)
    )
    duplicate_step = manager.process_next()
    assert duplicate_step is not None
    assert manager.get_order(record.intent.order_id).state is OrderState.CANCELED


def test_replace_request_and_acknowledgment_are_stage4_events() -> None:
    manager, record = _active_manager()
    request = OrderLifecyclePayload(
        str(record.intent.order_id),
        "replace-request-1",
        client_order_id="client-replaced",
        requested_leaves_quantity="1",
    )
    acknowledgment = OrderLifecyclePayload(
        str(record.intent.order_id), "replace-ack-1", replacement_sequence=1
    )
    manager.schedule_lifecycle_event(EventType.ORDER_REPLACE_REQUESTED, request, TimestampNs(13))
    manager.schedule_lifecycle_event(EventType.ORDER_REPLACED, acknowledgment, TimestampNs(14))
    manager.process_next()
    manager.process_next()
    updated = manager.get_order(record.intent.order_id)
    assert updated.client_order_id == "client-replaced"
    assert updated.original_client_order_id == record.client_order_id
    assert updated.accepted_quantity.amount == Decimal("1")
    assert updated.leaves_quantity.amount == Decimal("1")


def test_replace_rejection_and_order_rejection_use_stage4_events() -> None:
    manager, record = _active_manager()
    manager.schedule_lifecycle_event(
        EventType.ORDER_REPLACE_REQUESTED,
        OrderLifecyclePayload(
            str(record.intent.order_id),
            "replace-request-2",
            client_order_id="client-rejected",
            requested_leaves_quantity="1",
        ),
        TimestampNs(13),
    )
    manager.schedule_lifecycle_event(
        EventType.ORDER_REPLACE_REJECTED,
        OrderLifecyclePayload(
            str(record.intent.order_id), "replace-reject-2", replacement_sequence=1
        ),
        TimestampNs(14),
    )
    manager.process_next()
    manager.process_next()
    assert manager.get_order(record.intent.order_id).state is OrderState.ACKED
    pending = _new_manager()
    rejected = pending.submit(_intent(), TimestampNs(11))
    pending.schedule_lifecycle_event(
        EventType.OMS_ORDER_REJECTED,
        OrderLifecyclePayload(
            str(rejected.intent.order_id),
            "reject-event-1",
            rejection_code=OrderRejectionCode.INVALID_PROPOSAL.value,
            reason="external validation rejection",
        ),
        TimestampNs(12),
    )
    pending.process_next()
    assert pending.get_order(rejected.intent.order_id).state is OrderState.REJECTED


def test_expiration_and_recovery_are_stage4_lifecycle_events() -> None:
    manager, record = _active_manager()
    manager.schedule_lifecycle_event(
        EventType.ORDER_EXPIRED,
        OrderLifecyclePayload(
            str(record.intent.order_id), "expiry-event-1", reason="no eligible open"
        ),
        TimestampNs(20),
    )
    manager.process_next()
    assert manager.get_order(record.intent.order_id).state is OrderState.EXPIRED
    recovery, record2 = _active_manager()
    recovery.schedule_lifecycle_event(
        EventType.OMS_ORDER_ORPHANED,
        OrderLifecyclePayload(str(record2.intent.order_id), "orphan-event-1", reason="restart gap"),
        TimestampNs(13),
    )
    recovery.process_next()
    recovery.schedule_lifecycle_event(
        EventType.OMS_ORDER_RECONCILED,
        OrderLifecyclePayload(str(record2.intent.order_id), "reconcile-event-1"),
        TimestampNs(14),
    )
    recovery.process_next()
    assert recovery.get_order(record2.intent.order_id).state is OrderState.ACKED


def test_reconciliation_failure_halts_future_execution() -> None:
    manager, fill_record = _manager_with_fill()
    extra_fill = replace(
        fill_record.fill,
        fill_id=FillId("untracked-fill"),
        order_id=OrderId("untracked-order"),
        fill_quantity=Quantity(Decimal("1")),
    )
    identity = InstrumentIdentity(
        InstrumentId("BTC-USDT"),
        VenueId("SPOT"),
        "BTC/USDT",
        Currency("BTC"),
        Currency("USDT"),
        "BTCUSDT",
    )
    manager.ledger.apply_fill(
        extra_fill,
        identity,
        source_reference="untracked-ledger-fill",
        event_id="untracked-ledger-event",
    )
    with pytest.raises(RuntimeError, match="execution is halted"):
        manager._assert_reconciled()
    assert manager.halted
    with pytest.raises(RuntimeError, match="OMS is halted"):
        manager.process_next()


def test_batch_partial_fill_expires_remaining_leaves_and_reports_deviation() -> None:
    manager = _new_manager(fill_model=DeterministicPartialFillModel((Decimal("0.5"),)))
    intent = replace(
        _intent(),
        order_id=OrderId("batch-partial-buy"),
        idempotency_key="9" * 64,
        execution_model_id=manager.fill_model.model_id,
    )
    price = ExecutionPrice(
        Price(Decimal("100")), TimestampNs(20), DatasetRevisionId("revision-1"), "partial-open"
    )
    batch = _execution_batch((), (intent,), ((InstrumentId("BTC-USDT"), price),))
    result = manager.schedule_batch(batch)
    record = manager.get_order(intent.order_id)
    assert record.state is OrderState.EXPIRED
    assert record.cumulative_filled_quantity == Quantity(Decimal("0.5"))
    assert record.leaves_quantity == Quantity(Decimal(0))
    assert result.order_reports[0].target_deviation_quantity == Quantity(Decimal("1.5"))
    assert [event.source_priority for event in result.events] == [1, 2, 3]
    assert result.reconciliation.reconciled


def test_reconciliation_uses_initial_portfolio_position_and_fill_baseline() -> None:
    account = PortfolioAccount(
        "account",
        Currency("USDT"),
        Money(Decimal("10000"), Currency("USDT")),
        TimestampNs(1),
        sha256(b"cfg").hexdigest(),
    )
    ledger = PortfolioLedger(account)
    identity = InstrumentIdentity(
        InstrumentId("BTC-USDT"),
        VenueId("SPOT"),
        "BTC/USDT",
        Currency("BTC"),
        Currency("USDT"),
        "BTCUSDT",
    )
    opening_fill = Fill(
        FillId("opening-fill"),
        OrderId("opening-order"),
        InstrumentId("BTC-USDT"),
        OrderSide.BUY,
        Quantity(Decimal("1")),
        Price(Decimal("100")),
        Decimal("0"),
        Currency("USDT"),
        TimestampNs(2),
        LiquidityFlag.MAKER,
    )
    ledger.apply_fill(
        opening_fill, identity, source_reference="opening-position", event_id="opening-ledger-event"
    )
    manager = OrderManager(ledger, make_scheduler_for_test(), lambda _: identity)
    assert manager._assert_reconciled().reconciled
    intent = replace(
        _intent(),
        order_id=OrderId("incremental-buy"),
        idempotency_key="a" * 64,
        eligible_execution_timestamp_ns=TimestampNs(20),
    )
    manager.submit(intent, TimestampNs(11))
    manager.acknowledge(intent.order_id, TimestampNs(12))
    manager.schedule_fills(
        intent.order_id,
        ExecutionPrice(
            Price(Decimal("100")),
            TimestampNs(20),
            DatasetRevisionId("revision-1"),
            "incremental-open",
        ),
    )
    manager.process_next()
    assert manager._assert_reconciled().reconciled
    assert ledger.position(InstrumentId("BTC-USDT")).quantity == Decimal("3")


def test_batch_reprocesses_provisional_cash_rejection_after_actual_sell_cash() -> None:
    manager = _new_manager()
    intent = replace(
        _intent(),
        order_id=OrderId("cash-rejected-buy"),
        idempotency_key="b" * 64,
    )
    price = ExecutionPrice(
        Price(Decimal("100")), TimestampNs(20), DatasetRevisionId("revision-1"), "cash-recheck-open"
    )
    provisional = _execution_batch((), (intent,), ((InstrumentId("BTC-USDT"), price),))
    batch = replace(
        provisional,
        batch_id="provisional-cash-rejection",
        scaled_buy_intents=(),
        buy_rejections=(
            PlanningRejection(
                InstrumentId("BTC-USDT"),
                PlanningRejectionCode.INSUFFICIENT_CASH,
                "provisional planning cash could not fund one valid step",
            ),
        ),
        post_sell_available_cash=Money(Decimal("1"), Currency("USDT")),
        cash_scaling_factor=Decimal(0),
        required_buy_cash=Decimal(0),
        residual_cash=Decimal("1"),
        attempted_scaled_buy_quantities=((InstrumentId("BTC-USDT"), Decimal(0)),),
        discarded_buy_quantities=((InstrumentId("BTC-USDT"), Decimal("2")),),
    )
    result = manager.schedule_batch(batch)
    record = manager.get_order(intent.order_id)
    assert record.state is OrderState.FILLED
    assert record.accepted_quantity == intent.requested_quantity
    assert result.actual_post_sell_cash == Money(Decimal("10000"), Currency("USDT"))
    assert result.accepted_buy_quantities == ((str(intent.order_id), intent.requested_quantity),)


def test_completed_batch_result_survives_checkpoint_and_replay() -> None:
    manager = _new_manager()
    intent = replace(
        _intent(), order_id=OrderId("checkpointed-batch-buy"), idempotency_key="c" * 64
    )
    price = ExecutionPrice(
        Price(Decimal("100")),
        TimestampNs(20),
        DatasetRevisionId("revision-1"),
        "checkpoint-batch-open",
    )
    batch = _execution_batch((), (intent,), ((InstrumentId("BTC-USDT"), price),))
    result = manager.schedule_batch(batch)
    checkpoint = manager.checkpoint()
    restored = OrderManager.restore(
        manager.ledger,
        make_scheduler_for_test(),
        lambda _: InstrumentIdentity(
            InstrumentId("BTC-USDT"),
            VenueId("SPOT"),
            "BTC/USDT",
            Currency("BTC"),
            Currency("USDT"),
            "BTCUSDT",
        ),
        checkpoint,
    )
    assert restored.schedule_batch(batch) == result
    assert restored.batch_results == (result,)


def test_batch_contracts_reject_invalid_identity_ordering_and_reconciliation() -> None:
    manager = _new_manager()
    first = replace(_intent(), order_id=OrderId("contract-buy-a"), idempotency_key="d" * 64)
    second = replace(_intent(), order_id=OrderId("contract-buy-b"), idempotency_key="e" * 64)
    price = ExecutionPrice(
        Price(Decimal("100")), TimestampNs(20), DatasetRevisionId("revision-1"), "contract-open"
    )
    batch = _execution_batch((), (first, second), ((InstrumentId("BTC-USDT"), price),))
    result = manager.schedule_batch(batch)

    with pytest.raises(ValueError, match="identity"):
        BuyAffordabilityDecision(
            "", TimestampNs(20), Quantity(Decimal("1")), None, None, "transition"
        )
    with pytest.raises(ValueError, match="either accept"):
        BuyAffordabilityDecision("order", TimestampNs(20), None, None, None, "transition")
    with pytest.raises(ValueError, match="positive"):
        BuyAffordabilityDecision(
            "order", TimestampNs(20), Quantity(Decimal(0)), None, None, "transition"
        )
    with pytest.raises(ValueError, match="reason"):
        BuyAffordabilityDecision(
            "order", TimestampNs(20), None, OrderRejectionCode.INSUFFICIENT_CASH, None, "transition"
        )
    with pytest.raises(ValueError, match="batch ID"):
        BatchCashSnapshot("", Money(Decimal("1"), Currency("USDT")))

    plan = PendingBatchPlan(
        batch,
        TimestampNs(20),
        (),
        (str(first.order_id), str(second.order_id)),
        (str(first.order_id), str(second.order_id)),
        ((InstrumentId("BTC-USDT"), price),),
        (),
    )
    assert plan.batch.batch_id == batch.batch_id
    with pytest.raises(ValueError, match="timestamp"):
        replace(plan, timestamp_ns=TimestampNs(21))
    with pytest.raises(ValueError, match="event IDs"):
        replace(plan, pending_event_ids=("event", "event"))
    with pytest.raises(ValueError, match="order IDs"):
        replace(plan, all_order_ids=("same", "same"))

    with pytest.raises(ValueError, match="account ID"):
        PostExecutionAccountSnapshot(
            "", TimestampNs(20), manager.ledger.state, "0" * 64, None, None
        )
    with pytest.raises(ValueError, match="SHA-256"):
        PostExecutionAccountSnapshot(
            "account", TimestampNs(20), manager.ledger.state, "bad", None, None
        )

    with pytest.raises(ValueError, match="provenance"):
        replace(result, dataset_revision_id="")
    with pytest.raises(ValueError, match="currencies"):
        replace(result, actual_post_sell_cash=Money(Decimal("1"), Currency("EUR")))
    with pytest.raises(ValueError, match="timestamp"):
        replace(
            result,
            post_execution_snapshot=replace(
                result.post_execution_snapshot, timestamp_ns=TimestampNs(21)
            ),
        )
    with pytest.raises(ValueError, match="events"):
        replace(result, events=(result.events[0], result.events[0]))
    with pytest.raises(ValueError, match="order reports"):
        replace(result, order_reports=(result.order_reports[0], result.order_reports[0]))
    with pytest.raises(ValueError, match="accepted buy quantities"):
        replace(result, accepted_buy_quantities=tuple(reversed(result.accepted_buy_quantities)))
    with pytest.raises(ValueError, match="target deviations"):
        replace(result, target_deviations=tuple(reversed(result.target_deviations)))
    with pytest.raises(ValueError, match="failed reconciliation"):
        replace(result, reconciliation=SimpleNamespace(reconciled=False))


def test_same_timestamp_batch_uses_explicit_phase_order_without_changing_direct_submit() -> None:
    intent = replace(
        _intent(),
        order_id=OrderId("same-time-buy"),
        decision_ts_ns=TimestampNs(20),
        eligible_execution_timestamp_ns=TimestampNs(20),
        idempotency_key="7" * 64,
    )
    price = ExecutionPrice(
        Price(Decimal("100")), TimestampNs(20), DatasetRevisionId("revision-1"), "same-time-open"
    )
    direct_manager = _new_manager()
    direct = direct_manager.submit(intent, TimestampNs(20))
    assert direct.state is OrderState.REJECTED

    manager = _new_manager()
    ordinary = _execution_batch((), (intent,), ((intent.instrument_id, price),))
    batch = replace(
        ordinary,
        batch_id=sha256(b"same-timestamp-phase-ordered").hexdigest(),
        decision_timestamp_ns=20,
        same_timestamp_phase_ordered=True,
    )
    result = manager.schedule_batch(batch)

    assert [event.event_type for event in result.events] == [
        EventType.OMS_BUY_BATCH_READY,
        EventType.SIMULATED_FILL_RECORDED,
    ]
    assert [event.source_priority for event in result.events] == [2, 3]
    assert manager.get_order(intent.order_id).state is OrderState.FILLED
    assert result.reconciliation.reconciled
