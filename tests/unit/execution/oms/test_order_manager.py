"""Stage 6.4 order lifecycle, fill and ledger integration tests."""

from decimal import Decimal
from hashlib import sha256

import pytest

from momentum_research_lab.domain.enums import OrderSide, OrderType
from momentum_research_lab.domain.identifiers import (
    DatasetRevisionId,
    FillId,
    InstrumentId,
    OrderId,
    RunId,
    StrategyId,
    VenueId,
)
from momentum_research_lab.domain.instruments import InstrumentIdentity
from momentum_research_lab.domain.orders import Fill, OrderIntent
from momentum_research_lab.domain.primitives import Currency, Money, Price, Quantity, TimestampNs
from momentum_research_lab.engine.events.dispatcher import EventBus
from momentum_research_lab.engine.events.registry import build_default_event_registry
from momentum_research_lab.engine.replay.journal_records import event_from_primitive, event_to_primitive
from momentum_research_lab.engine.scheduler.event_queue import EventQueue
from momentum_research_lab.engine.scheduler.scheduler import EventScheduler
from momentum_research_lab.execution.costs.cost_models import ExecutionCostEngine
from momentum_research_lab.execution.costs.cost_models import (
    ExecutionCostScenario,
    ExecutionCostScenarioName,
)
from momentum_research_lab.execution.oms import (
    DeterministicPartialFillModel,
    FillIdempotencyLedger,
    FillProcessor,
    LifecycleEvent,
    NextOpenAssumedFullFill,
    OrderManager,
    OrderRejectionCode,
    OrderState,
    OrderStateMachine,
    reconcile_oms,
)
from momentum_research_lab.execution.oms.expiration import expire_unfilled_orders
from momentum_research_lab.execution.prices import ExecutionPrice
from momentum_research_lab.portfolio.account import PortfolioAccount
from momentum_research_lab.portfolio.ledger import PortfolioLedger


def make_identity() -> InstrumentIdentity:
    return InstrumentIdentity(
        InstrumentId("BTC-USDT"),
        VenueId("SPOT"),
        "BTC/USDT",
        Currency("BTC"),
        Currency("USDT"),
        "BTCUSDT",
    )


def make_ledger() -> PortfolioLedger:
    account = PortfolioAccount(
        "research-account",
        Currency("USDT"),
        Money(Decimal("10000"), Currency("USDT")),
        TimestampNs(1),
        sha256(b"account-config").hexdigest(),
    )
    return PortfolioLedger(account)


def make_scheduler() -> EventScheduler:
    registry = build_default_event_registry()
    return EventScheduler(EventBus(registry), EventQueue(registry))


def make_intent(
    order_id: str = "order-1",
    *,
    side: OrderSide = OrderSide.BUY,
    quantity: str = "2",
    model_id: str = "NEXT_OPEN_ASSUMED_FULL_FILL",
    order_type: OrderType = OrderType.MARKET,
) -> OrderIntent:
    return OrderIntent(
        OrderId(order_id),
        InstrumentId("BTC-USDT"),
        side,
        order_type,
        Quantity(Decimal(quantity)),
        TimestampNs(10),
        StrategyId("momentum"),
        RunId("run-1"),
        price_limit=Price(Decimal("100")) if order_type is OrderType.LIMIT else None,
        account_id="research-account",
        proposal_id="a" * 64,
        decision_reference_price=Price(Decimal("100")),
        eligible_execution_timestamp_ns=TimestampNs(20),
        quantity_step=Quantity(Decimal("0.1")),
        metadata_revision_id="metadata-r1",
        execution_model_id=model_id,
        configuration_hash="b" * 64,
        dataset_revision_id=DatasetRevisionId("dataset-r1"),
        idempotency_key="c" * 64,
        minimum_quantity=Quantity(Decimal("0.1")),
    )


def make_manager(
    *,
    fill_model=None,
    ledger: PortfolioLedger | None = None,
    scheduler: EventScheduler | None = None,
) -> OrderManager:
    return OrderManager(
        ledger or make_ledger(),
        scheduler or make_scheduler(),
        lambda instrument_id: make_identity(),
        fill_model=fill_model or NextOpenAssumedFullFill(),
        cost_engine=ExecutionCostEngine.from_scenario(
            ExecutionCostScenario.named(ExecutionCostScenarioName.BASELINE)
        ),
    )


def make_open() -> ExecutionPrice:
    return ExecutionPrice(
        Price(Decimal("100")),
        TimestampNs(20),
        DatasetRevisionId("dataset-r1"),
        "bar-open-20",
    )


def accepted_order(manager: OrderManager, intent: OrderIntent | None = None):
    record = manager.submit(intent or make_intent(), TimestampNs(11))
    if record.state is OrderState.NEW_PENDING:
        record = manager.acknowledge(record.intent.order_id, TimestampNs(12))
    return record


def test_full_fill_is_scheduled_and_booked_once() -> None:
    manager = make_manager()
    record = accepted_order(manager)
    result = FillProcessor(manager).process_open(str(record.intent.order_id), make_open())
    updated = manager.get_order(record.intent.order_id)
    assert updated.state is OrderState.FILLED
    assert updated.cumulative_filled_quantity.amount == Decimal("2")
    assert updated.leaves_quantity.amount == Decimal("0")
    assert len(result.fills) == 1
    assert result.fills[0].fill.fill_price.amount == Decimal("100.05")
    assert result.fills[0].fill.liquidity_flag.value == "TAKER"
    assert manager.ledger.position(InstrumentId("BTC-USDT")).quantity == Decimal("2")
    assert manager.ledger.state.applied_fills
    assert reconcile_oms(manager, manager.ledger).reconciled


def test_fixture_partial_fills_preserve_leaves_and_charge_each_fill() -> None:
    model = DeterministicPartialFillModel((Decimal("0.4"), Decimal("0.6")))
    manager = make_manager(fill_model=model)
    record = accepted_order(manager, make_intent(model_id=model.model_id, quantity="1"))
    result = FillProcessor(manager).process_open(str(record.intent.order_id), make_open())
    updated = manager.get_order(record.intent.order_id)
    assert len(result.fills) == 2
    assert updated.state is OrderState.FILLED
    assert updated.cumulative_filled_quantity.amount == Decimal("1")
    assert updated.leaves_quantity.amount == 0
    assert len({item.fill.fill_id for item in result.fills}) == 2
    assert manager.ledger.state.total_fees == sum(
        (item.fill.fee for item in result.fills), Decimal(0)
    )


def test_partial_fill_during_cancel_race_remains_cancel_pending() -> None:
    model = DeterministicPartialFillModel((Decimal("0.5"),))
    manager = make_manager(fill_model=model)
    record = accepted_order(manager, make_intent(model_id=model.model_id))
    manager.request_cancel(record.intent.order_id, TimestampNs(15))
    FillProcessor(manager).process_open(str(record.intent.order_id), make_open())
    updated = manager.get_order(record.intent.order_id)
    assert updated.state is OrderState.PARTIALLY_FILLED
    assert updated.pending_cancel
    assert updated.leaves_quantity.amount == Decimal("1.5")
    canceled = manager.acknowledge_cancel(record.intent.order_id, TimestampNs(21))
    assert canceled.state is OrderState.CANCELED
    assert canceled.accepted_quantity.amount == Decimal("0.5")
    assert canceled.leaves_quantity.amount == Decimal("0")


def test_full_fill_wins_cancel_race_and_late_ack_does_not_regress() -> None:
    manager = make_manager()
    record = accepted_order(manager)
    manager.request_cancel(record.intent.order_id, TimestampNs(15))
    FillProcessor(manager).process_open(str(record.intent.order_id), make_open())
    before = manager.get_order(record.intent.order_id)
    after = manager.acknowledge_cancel(record.intent.order_id, TimestampNs(21))
    assert before.state is OrderState.FILLED
    assert after.state is OrderState.FILLED
    assert after.leaves_quantity.amount == 0
    assert manager.transitions[-1].reason == "late cancel acknowledgment after full fill"


def test_replace_reduces_leaves_without_changing_order_chain_identity() -> None:
    manager = make_manager()
    record = accepted_order(manager)
    pending = manager.request_replace(
        record.intent.order_id, "client-order-2", Quantity(Decimal("1.2")), TimestampNs(15)
    )
    assert pending.state is OrderState.REPLACE_PENDING
    replaced = manager.acknowledge_replace(record.intent.order_id, 1, TimestampNs(16))
    assert replaced.state is OrderState.ACKED
    assert replaced.client_order_id == "client-order-2"
    assert replaced.original_client_order_id == record.client_order_id
    assert replaced.accepted_quantity.amount == Decimal("1.2")
    assert replaced.leaves_quantity.amount == Decimal("1.2")


def test_replace_ack_after_fill_does_not_restore_old_leaves() -> None:
    manager = make_manager()
    record = accepted_order(manager)
    manager.request_replace(
        record.intent.order_id, "client-order-2", Quantity(Decimal("1")), TimestampNs(15)
    )
    FillProcessor(manager).process_open(str(record.intent.order_id), make_open())
    filled = manager.get_order(record.intent.order_id)
    assert filled.state is OrderState.FILLED
    late = manager.acknowledge_replace(record.intent.order_id, 1, TimestampNs(21))
    assert late.state is OrderState.FILLED
    assert late.leaves_quantity.amount == 0


def test_rejected_order_retains_original_intent_and_structured_reason() -> None:
    manager = make_manager()
    intent = make_intent(order_type=OrderType.LIMIT)
    record = manager.submit(intent, TimestampNs(11))
    assert record.state is OrderState.REJECTED
    assert record.rejection_code is OrderRejectionCode.UNSUPPORTED_ORDER_TYPE
    assert record.intent == intent
    assert manager.ledger.state.ledger_sequence == 1
    assert manager.ledger.available_cash.amount == Decimal("10000")


def test_expiration_never_substitutes_another_price() -> None:
    manager = make_manager()
    record = accepted_order(manager)
    with pytest.raises(ValueError, match="before its eligible"):
        manager.expire(record.intent.order_id, TimestampNs(19), "no open")
    expired = expire_unfilled_orders(manager, TimestampNs(20))
    assert len(expired) == 1
    assert expired[0].state is OrderState.EXPIRED
    assert expired[0].leaves_quantity.amount == Decimal(0)
    assert expired[0].accepted_quantity.amount == Decimal(0)
    assert manager.fills == ()


def test_opposite_side_intents_at_same_boundary_are_rejected() -> None:
    manager = make_manager()
    accepted_order(manager, make_intent("buy-1"))
    sell = manager.submit(
        make_intent("sell-1", side=OrderSide.SELL), TimestampNs(11)
    )
    assert sell.state is OrderState.REJECTED
    assert sell.rejection_code is OrderRejectionCode.INVALID_PROPOSAL


def test_fill_event_payload_round_trips_through_typed_replay_decoder() -> None:
    manager = make_manager()
    record = accepted_order(manager)
    events = manager.schedule_fills(record.intent.order_id, make_open())
    registry = manager.scheduler.event_bus.registry
    restored = event_from_primitive(event_to_primitive(events[0]), registry)
    assert restored == events[0]
    assert restored.payload.fill_id == events[0].payload.fill_id


def test_checkpoint_restore_requires_ledger_fill_agreement() -> None:
    manager = make_manager()
    record = accepted_order(manager)
    FillProcessor(manager).process_open(str(record.intent.order_id), make_open())
    checkpoint = manager.checkpoint()
    restored = OrderManager.restore(
        manager.ledger,
        make_scheduler(),
        lambda instrument_id: make_identity(),
        checkpoint,
    )
    assert restored.orders == manager.orders
    assert restored.fills == manager.fills
    assert reconcile_oms(restored, manager.ledger).reconciled


def test_fill_idempotency_detects_exact_and_conflicting_duplicates() -> None:
    ledger = FillIdempotencyLedger()
    fill = Fill(
        FillId("fill-1"),
        OrderId("order-1"),
        InstrumentId("BTC-USDT"),
        OrderSide.BUY,
        Quantity(Decimal("1")),
        Price(Decimal("100")),
        Decimal("0.1"),
        Currency("USDT"),
        TimestampNs(20),
    )
    assert ledger.register(fill)
    assert not ledger.register(fill)
    conflicting = Fill(
        fill.fill_id,
        fill.order_id,
        fill.instrument_id,
        fill.side,
        fill.fill_quantity,
        Price(Decimal("101")),
        fill.fee,
        fill.fee_currency,
        fill.execution_ts_ns,
    )
    with pytest.raises(ValueError, match="conflicting"):
        ledger.register(conflicting)


def test_partial_fill_model_cannot_exceed_accepted_leaves() -> None:
    model = DeterministicPartialFillModel((Decimal("3"),))
    manager = make_manager(fill_model=model)
    record = accepted_order(manager, make_intent(model_id=model.model_id, quantity="2"))
    with pytest.raises(ValueError, match="capacity exceeds accepted order leaves"):
        manager.schedule_fills(record.intent.order_id, make_open())



def test_insufficient_cash_rejects_fill_without_mutating_ledger() -> None:
    manager = make_manager()
    record = accepted_order(manager, make_intent(quantity="100"))
    before = manager.ledger.state
    FillProcessor(manager).process_open(str(record.intent.order_id), make_open())
    updated = manager.get_order(record.intent.order_id)
    assert updated.state is OrderState.REJECTED
    assert updated.rejection_code is OrderRejectionCode.INSUFFICIENT_CASH
    assert manager.ledger.state == before
    assert manager.fills == ()


def test_replace_rejection_restores_previous_valid_state() -> None:
    manager = make_manager()
    record = accepted_order(manager)
    manager.request_replace(
        record.intent.order_id, "client-order-2", Quantity(Decimal("1")), TimestampNs(15)
    )
    restored = manager.reject_replace(record.intent.order_id, 1, TimestampNs(16))
    assert restored.state is OrderState.ACKED
    assert restored.leaves_quantity.amount == Decimal("2")
    assert restored.pending_replacement is None


def test_stale_replace_ack_does_not_change_current_leaves() -> None:
    manager = make_manager()
    record = accepted_order(manager)
    manager.request_replace(
        record.intent.order_id, "client-order-2", Quantity(Decimal("1")), TimestampNs(15)
    )
    before = manager.get_order(record.intent.order_id)
    stale = manager.acknowledge_replace(record.intent.order_id, 0, TimestampNs(16))
    assert stale.state is before.state
    assert stale.leaves_quantity == before.leaves_quantity
    assert stale.pending_replacement == before.pending_replacement


def test_insufficient_inventory_rejects_sale_without_ledger_mutation() -> None:
    manager = make_manager()
    record = accepted_order(manager, make_intent(side=OrderSide.SELL, quantity="1"))
    before = manager.ledger.state
    FillProcessor(manager).process_open(str(record.intent.order_id), make_open())
    updated = manager.get_order(record.intent.order_id)
    assert updated.state is OrderState.REJECTED
    assert updated.rejection_code is OrderRejectionCode.INSUFFICIENT_INVENTORY
    assert manager.ledger.state == before


def test_duplicate_cancel_ack_is_audited_without_state_regression() -> None:
    manager = make_manager()
    record = accepted_order(manager)
    manager.request_cancel(record.intent.order_id, TimestampNs(15))
    canceled = manager.acknowledge_cancel(record.intent.order_id, TimestampNs(16))
    duplicate = manager.acknowledge_cancel(record.intent.order_id, TimestampNs(17))
    assert canceled.state is OrderState.CANCELED
    assert duplicate.state is OrderState.CANCELED
    assert manager.transitions[-1].reason == "duplicate cancel acknowledgment"


def test_duplicate_replace_rejection_is_idempotent() -> None:
    manager = make_manager()
    record = accepted_order(manager)
    manager.request_replace(
        record.intent.order_id, "client-order-2", Quantity(Decimal("1")), TimestampNs(15)
    )
    first = manager.reject_replace(record.intent.order_id, 1, TimestampNs(16))
    second = manager.reject_replace(record.intent.order_id, 1, TimestampNs(17))
    assert first.state is OrderState.ACKED
    assert second.state is OrderState.ACKED
    assert second.leaves_quantity.amount == Decimal("2")


def test_execution_report_and_history_are_read_only_projections() -> None:
    manager = make_manager()
    record = accepted_order(manager)
    report = manager.execution_report(record.intent.order_id)
    assert report.state is OrderState.ACKED
    assert report.accepted_quantity.amount == Decimal("2")
    assert len(manager.history.for_order(str(record.intent.order_id))) == 2


def test_fill_idempotency_snapshot_restores_entries() -> None:
    ledger = FillIdempotencyLedger()
    fill = Fill(
        FillId("fill-restore"),
        OrderId("order-restore"),
        InstrumentId("BTC-USDT"),
        OrderSide.BUY,
        Quantity(Decimal("1")),
        Price(Decimal("100")),
        Decimal("0.1"),
        Currency("USDT"),
        TimestampNs(20),
    )
    ledger.register(fill)
    restored = FillIdempotencyLedger.restore(ledger.entries)
    assert restored.entries == ledger.entries
    assert not restored.register(fill)

def test_terminal_state_machine_rejects_regression() -> None:
    assert OrderStateMachine.transition(OrderState.ACKED, LifecycleEvent.FULL_FILL) is OrderState.FILLED
    with pytest.raises(ValueError, match="terminal"):
        OrderStateMachine.transition(OrderState.FILLED, LifecycleEvent.CANCEL_ACK)


def test_recovery_state_is_not_silently_accepted() -> None:
    manager = make_manager()
    record = accepted_order(manager)
    unknown = manager.mark_unknown(record.intent.order_id, TimestampNs(14), "replay mismatch")
    assert unknown.state is OrderState.UNKNOWN_RECONCILE
    with pytest.raises(ValueError, match="cannot silently accept"):
        manager.reconcile_recovery_state(record.intent.order_id, TimestampNs(15), accepted=False)
    recovered = manager.reconcile_recovery_state(
        record.intent.order_id, TimestampNs(16), accepted=True
    )
    assert recovered.state is OrderState.ACKED
