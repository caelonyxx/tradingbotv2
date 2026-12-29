"""Adversarial validation tests for immutable OMS records and fill models."""

from dataclasses import replace
from decimal import Decimal
from hashlib import sha256

import pytest

from momentum_research_lab.domain.enums import OrderSide, OrderType
from momentum_research_lab.domain.identifiers import (
    DatasetRevisionId, FillId, InstrumentId, OrderId, RunId, StrategyId, VenueId
)
from momentum_research_lab.domain.instruments import InstrumentIdentity
from momentum_research_lab.domain.orders import OrderIntent
from momentum_research_lab.domain.primitives import Currency, Money, Price, Quantity, TimestampNs
from momentum_research_lab.engine.events.dispatcher import EventBus
from momentum_research_lab.engine.events.registry import build_default_event_registry
from momentum_research_lab.engine.scheduler.event_queue import EventQueue
from momentum_research_lab.engine.scheduler.scheduler import EventScheduler
from momentum_research_lab.execution.costs.cost_models import (
    ExecutionCostEngine, ExecutionCostScenario, ExecutionCostScenarioName
)
from momentum_research_lab.execution.oms.execution_reports import OrderExecutionReport
from momentum_research_lab.execution.oms.fill_models import (
    DeterministicPartialFillModel, FillModelContext, FillSlice, NextOpenAssumedFullFill
)
from momentum_research_lab.execution.oms.fills import Fill, SimulatedFillRecord
from momentum_research_lab.execution.oms.history import OrderHistory
from momentum_research_lab.execution.oms.idempotency import FillIdempotencyLedger
from momentum_research_lab.execution.oms.models import (
    LifecycleEvent, OmsCheckpoint, OrderRecord, OrderRejectionCode, OrderState,
    OrderTransition, PendingReplacement
)
from momentum_research_lab.execution.oms.order_manager import OrderManager
from momentum_research_lab.execution.oms.order_records import OrderRecord as PublicOrderRecord
from momentum_research_lab.execution.oms.rejection import OrderRejectionCode as PublicRejectionCode
from momentum_research_lab.execution.oms.state_machine import OrderStateMachine, TERMINAL_STATES
from momentum_research_lab.execution.oms.transitions import OrderTransition as PublicOrderTransition
from momentum_research_lab.execution.prices import ExecutionPrice
from momentum_research_lab.portfolio.account import PortfolioAccount
from momentum_research_lab.portfolio.ledger import PortfolioLedger


def _intent(*, order_type: OrderType = OrderType.MARKET, model_id: str = "NEXT_OPEN_ASSUMED_FULL_FILL") -> OrderIntent:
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
        intent, "client-1", None, OrderState.NEW_PENDING,
        Quantity(Decimal(0)), Quantity(Decimal(0)), Quantity(Decimal(0)),
        TimestampNs(11), TimestampNs(11)
    )


def _manager_with_fill() -> tuple[OrderManager, SimulatedFillRecord]:
    account = PortfolioAccount(
        "account", Currency("USDT"), Money(Decimal("10000"), Currency("USDT")),
        TimestampNs(1), sha256(b"cfg").hexdigest()
    )
    ledger = PortfolioLedger(account)
    registry = build_default_event_registry()
    scheduler = EventScheduler(EventBus(registry), EventQueue(registry))
    identity = InstrumentIdentity(
        InstrumentId("BTC-USDT"), VenueId("SPOT"), "BTC/USDT",
        Currency("BTC"), Currency("USDT"), "BTCUSDT"
    )
    manager = OrderManager(
        ledger, scheduler, lambda _: identity,
        cost_engine=ExecutionCostEngine.from_scenario(
            ExecutionCostScenario.named(ExecutionCostScenarioName.BASELINE)
        )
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
        "contract-order", OrderState.ACKED, LifecycleEvent.PARTIAL_FILL,
        OrderState.PARTIALLY_FILLED, "event-1", TimestampNs(20),
        Decimal(0), Decimal("0.5"), Decimal("2"), Decimal("1.5"), "partial fill"
    )


def test_public_oms_contract_exports_are_stable() -> None:
    assert PublicOrderRecord is OrderRecord
    assert PublicRejectionCode is OrderRejectionCode
    assert PublicOrderTransition is OrderTransition
    assert TERMINAL_STATES == {
        OrderState.FILLED, OrderState.CANCELED, OrderState.REJECTED, OrderState.EXPIRED
    }


@pytest.mark.parametrize(
    "replacement, message",
    [
        (PendingReplacement("", 1, Quantity(Decimal("1")), TimestampNs(10)), "client order ID"),
        (PendingReplacement("new", 0, Quantity(Decimal("1")), TimestampNs(10)), "sequence"),
        (PendingReplacement("new", 1, Quantity(Decimal(0)), TimestampNs(10)), "positive"),
    ],
)
def test_pending_replacement_rejects_invalid_identity_or_quantity(replacement, message) -> None:
    with pytest.raises(ValueError, match=message):
        replacement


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
        ({"accepted_quantity": Quantity(Decimal("-1")), "cumulative_filled_quantity": Quantity(Decimal("-1"))}, "nonnegative"),
        ({"accepted_quantity": Quantity(Decimal("3")), "cumulative_filled_quantity": Quantity(Decimal("2")), "leaves_quantity": Quantity(Decimal("1"))}, "cannot exceed"),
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
            pending, accepted_quantity=Quantity(Decimal("1")),
            leaves_quantity=Quantity(Decimal("1"))
        )
    with pytest.raises(ValueError, match="filled order"):
        replace(
            pending, state=OrderState.FILLED,
            accepted_quantity=Quantity(Decimal("2")),
            cumulative_filled_quantity=Quantity(Decimal("1")),
            leaves_quantity=Quantity(Decimal("1"))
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
            transition, event_type=LifecycleEvent.PARTIAL_FILL,
            leaves_quantity_before=Decimal("1"), leaves_quantity_after=Decimal("2")
        )


def test_order_transition_allows_leaves_increase_on_replacement() -> None:
    transition = _valid_transition()
    updated = replace(
        transition, event_type=LifecycleEvent.REPLACE_ACK,
        leaves_quantity_before=Decimal("1"), leaves_quantity_after=Decimal("1.5")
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


def test_fill_slice_rejects_zero_quantity_and_negative_ordinal() -> None:
    with pytest.raises(ValueError, match="positive"):
        FillSlice(Quantity(Decimal(0)), 0)
    with pytest.raises(ValueError, match="nonnegative"):
        FillSlice(Quantity(Decimal("1")), -1)


def test_fill_model_context_requires_exact_eligible_timestamp_and_revision() -> None:
    manager, _ = _manager_with_fill()
    record = manager.orders[0]
    with pytest.raises(ValueError, match="exact eligible"):
        FillModelContext(
            record, ExecutionPrice(
                Price(Decimal("100")), TimestampNs(21), DatasetRevisionId("revision-1"), "open"
            )
        )
    with pytest.raises(ValueError, match="dataset revision"):
        FillModelContext(
            record, ExecutionPrice(
                Price(Decimal("100")), TimestampNs(20), DatasetRevisionId("other"), "open"
            )
        )


def test_next_open_fill_model_rejects_limit_and_returns_empty_for_zero_leaves() -> None:
    model = NextOpenAssumedFullFill()
    limit_intent = _intent(order_type=OrderType.LIMIT)
    limit_record = replace(
        _pending_record(), intent=limit_intent,
        state=OrderState.ACKED,
        accepted_quantity=Quantity(Decimal("2")),
        leaves_quantity=Quantity(Decimal("2"))
    )
    price = ExecutionPrice(
        Price(Decimal("100")), TimestampNs(20), DatasetRevisionId("revision-1"), "open"
    )
    with pytest.raises(ValueError, match="unsupported order type"):
        model.generate(FillModelContext(limit_record, price))
    zero_leaves = replace(
        _pending_record(), state=OrderState.ACKED,
        accepted_quantity=Quantity(Decimal("2")),
        cumulative_filled_quantity=Quantity(Decimal("2")),
        leaves_quantity=Quantity(Decimal(0))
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
                replace(record, intent=_intent(order_type=OrderType.LIMIT, model_id=model.model_id)),
                ExecutionPrice(
                    Price(Decimal("100")), TimestampNs(20), DatasetRevisionId("revision-1"), "open"
                )
            )
        )


def test_simulated_fill_record_rejects_missing_provenance_and_mismatched_cost() -> None:
    manager, fill = _manager_with_fill()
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


def test_execution_report_rejects_invalid_identity_and_reconciliation() -> None:
    report = OrderExecutionReport(
        "order", OrderState.ACKED, Quantity(Decimal("2")), Quantity(Decimal("1")),
        Quantity(Decimal("1")), None, TimestampNs(10), TimestampNs(11)
    )
    assert report.state is OrderState.ACKED
    with pytest.raises(ValueError, match="nonempty"):
        replace(report, order_id="")
    with pytest.raises(ValueError, match="do not reconcile"):
        replace(report, leaves_quantity=Quantity(Decimal("2")))
    with pytest.raises(ValueError, match="precedes"):
        replace(report, updated_at_ns=TimestampNs(9))


def test_rejected_execution_report_requires_reason() -> None:
    report = OrderExecutionReport(
        "order", OrderState.REJECTED, Quantity(Decimal(0)), Quantity(Decimal(0)),
        Quantity(Decimal(0)), None, TimestampNs(10), TimestampNs(10)
    )
    with pytest.raises(ValueError, match="structured reason"):
        report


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
