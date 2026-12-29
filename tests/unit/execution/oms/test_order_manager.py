"""OMS lifecycle, deterministic fill, race, and ledger integration tests."""

from dataclasses import replace
from decimal import Decimal
from hashlib import sha256

import pytest

from momentum_research_lab.domain.enums import OrderSide, OrderType
from momentum_research_lab.engine.errors import HandlerExecutionError
from momentum_research_lab.domain.identifiers import (
    DatasetRevisionId,
    InstrumentId,
    OrderId,
    RunId,
    StrategyId,
    VenueId,
)
from momentum_research_lab.domain.instruments import InstrumentIdentity
from momentum_research_lab.domain.orders import OrderIntent
from momentum_research_lab.domain.primitives import Currency, Money, Price, Quantity, TimestampNs
from momentum_research_lab.execution.config import ExecutionConfig
from momentum_research_lab.execution.costs.cost_models import ExecutionCostEngine
from momentum_research_lab.execution.oms import (
    CapacityLimitedFillModel,
    NextOpenAssumedFullFill,
    OmsAction,
    OrderManager,
    OrderState,
    ReplaceRequest,
    build_oms_scheduler,
    build_simulated_fill,
)
from momentum_research_lab.execution.oms.idempotency import FillIdempotency
from momentum_research_lab.execution.oms.order_records import OrderRecord
from momentum_research_lab.execution.oms.rejection import RejectionCode
from momentum_research_lab.execution.oms.state_machine import transition_order
from momentum_research_lab.execution.prices import ExecutionPrice
from momentum_research_lab.portfolio.account import PortfolioAccount
from momentum_research_lab.portfolio.ledger import PortfolioLedger

USDT = Currency("USDT")
BTC = InstrumentId("BTCUSDT")
REVISION = DatasetRevisionId("daily-bars-r1")
DECISION = TimestampNs(100)
OPEN = TimestampNs(200)
CONFIG_HASH = sha256(b"oms-test-config").hexdigest()
PROPOSAL_ID = sha256(b"oms-test-proposal").hexdigest()


def identity() -> InstrumentIdentity:
    return InstrumentIdentity(
        BTC,
        VenueId("BINANCE_SPOT"),
        "BTC/USDT",
        Currency("BTC"),
        USDT,
        "BTCUSDT",
    )


def intent(order_id: str = "order-1", side: OrderSide = OrderSide.BUY) -> OrderIntent:
    return OrderIntent(
        OrderId(order_id),
        BTC,
        side,
        OrderType.MARKET,
        Quantity(Decimal("1")),
        DECISION,
        StrategyId("momentum-28d"),
        RunId("run-1"),
        account_id="research-account",
        proposal_id=PROPOSAL_ID,
        venue_id=VenueId("BINANCE_SPOT"),
        target_quantity=Quantity(Decimal("1")),
        current_quantity=Decimal(0),
        decision_reference_price=Price(Decimal("100")),
        eligible_execution_timestamp_ns=OPEN,
        quantity_step=Quantity(Decimal("0.001")),
        metadata_revision_id="metadata-r1",
        execution_model_id="NEXT_OPEN_ASSUMED_FULL_FILL",
        configuration_hash=CONFIG_HASH,
        dataset_revision_id=REVISION,
        idempotency_key=sha256(order_id.encode()).hexdigest(),
    )


def manager() -> tuple[OrderManager, PortfolioLedger]:
    account = PortfolioAccount(
        "research-account",
        USDT,
        Money(Decimal("10000"), USDT),
        TimestampNs(1),
        CONFIG_HASH,
    )
    ledger = PortfolioLedger(account)
    return OrderManager(ledger, build_oms_scheduler()), ledger


def accept_order(oms: OrderManager, order: OrderIntent | None = None) -> OrderRecord:
    item = order or intent()
    oms.submit(item, DECISION)
    oms.process_all()
    oms.validate(item.order_id, TimestampNs(110))
    oms.process_all()
    return oms.order(item.order_id)


def price() -> ExecutionPrice:
    return ExecutionPrice(Price(Decimal("100")), OPEN, REVISION, "market-open-1")


def make_fill(
    order: OrderRecord,
    quantity: Decimal = Decimal("1"),
    sequence: int = 1,
    model: NextOpenAssumedFullFill | CapacityLimitedFillModel | None = None,
):
    fill_model = model or NextOpenAssumedFullFill()
    allocation = fill_model.allocate(order)
    if quantity != Decimal("1"):
        allocation = type(allocation)(Quantity(quantity), quantity == order.leaves_quantity.amount)
    return build_simulated_fill(
        order,
        allocation,
        price(),
        identity(),
        ExecutionCostEngine.from_execution_config(ExecutionConfig()),
        fill_sequence=sequence,
        model_id=fill_model.model_id,
        model_version=fill_model.model_version,
    )


def test_order_created_acknowledged_and_fully_filled_once() -> None:
    oms, ledger = manager()
    accepted = accept_order(oms)
    assert accepted.state is OrderState.ACKED
    fill = make_fill(accepted)
    oms.schedule_fill(fill, identity())
    oms.process_all()
    completed = oms.order(accepted.order_id)
    assert completed.state is OrderState.FILLED
    assert completed.cumulative_filled_quantity.amount == Decimal("1")
    assert completed.leaves_quantity.amount == 0
    assert ledger.position(BTC).quantity == Decimal("1")
    assert ledger.available_cash.amount == Decimal("9899.84995")
    assert ledger.state.total_fees == Decimal("0.10005")
    assert oms.reconcile().passed


def test_duplicate_fill_event_does_not_apply_ledger_twice() -> None:
    oms, ledger = manager()
    accepted = accept_order(oms)
    fill = make_fill(accepted)
    oms.schedule_fill(fill, identity())
    oms.process_all()
    sequence = ledger.state.ledger_sequence
    oms.schedule_fill(fill, identity(), delivery_id="redelivery-2")
    oms.process_all()
    assert ledger.state.ledger_sequence == sequence
    assert len(oms.fills) == 1
    assert oms.order(accepted.order_id).cumulative_filled_quantity.amount == Decimal("1")


def test_partial_fills_reconcile_and_charge_commission_per_fill() -> None:
    oms, ledger = manager()
    accepted = accept_order(oms)
    first = make_fill(
        accepted,
        Decimal("0.4"),
        1,
        CapacityLimitedFillModel(Quantity(Decimal("0.4"))),
    )
    oms.schedule_fill(first, identity())
    oms.process_all()
    partial = oms.order(accepted.order_id)
    assert partial.state is OrderState.PARTIALLY_FILLED
    assert partial.leaves_quantity.amount == Decimal("0.6")
    second = make_fill(
        partial,
        Decimal("0.6"),
        2,
        CapacityLimitedFillModel(Quantity(Decimal("0.6"))),
    )
    oms.schedule_fill(second, identity())
    oms.process_all()
    assert oms.order(accepted.order_id).state is OrderState.FILLED
    assert ledger.position(BTC).quantity == Decimal("1")
    assert ledger.state.total_fees == first.fill.fee + second.fill.fee
    assert len(oms.fills) == 2
    assert oms.reconcile().passed


def test_cancel_pending_fill_then_cancel_ack_preserves_partial_inventory() -> None:
    oms, ledger = manager()
    accepted = accept_order(oms)
    oms.request_cancel(accepted.order_id, OPEN)
    oms.process_all()
    assert oms.order(accepted.order_id).state is OrderState.CANCEL_PENDING
    partial = make_fill(
        oms.order(accepted.order_id),
        Decimal("0.4"),
        1,
        CapacityLimitedFillModel(Quantity(Decimal("0.4"))),
    )
    oms.schedule_fill(partial, identity())
    oms.process_all()
    assert oms.order(accepted.order_id).state is OrderState.PARTIALLY_FILLED
    assert oms.order(accepted.order_id).cancel_requested
    oms.acknowledge_cancel(accepted.order_id, OPEN)
    oms.process_all()
    canceled = oms.order(accepted.order_id)
    assert canceled.state is OrderState.CANCELED
    assert canceled.leaves_quantity.amount == Decimal("0.6")
    assert ledger.position(BTC).quantity == Decimal("0.4")
    assert oms.reconcile().passed


def test_replace_reduces_leaves_and_preserves_order_chain() -> None:
    oms, _ = manager()
    accepted = accept_order(oms)
    request = ReplaceRequest(
        accepted.client_order_id,
        "client-order-1-r1",
        1,
        Quantity(Decimal("0.6")),
    )
    oms.request_replace(accepted.order_id, TimestampNs(120), request)
    oms.process_all()
    assert oms.order(accepted.order_id).state is OrderState.REPLACE_PENDING
    oms.acknowledge_replace(accepted.order_id, TimestampNs(130), request)
    oms.process_all()
    amended = oms.order(accepted.order_id)
    assert amended.state is OrderState.ACKED
    assert amended.requested_quantity.amount == Decimal("0.6")
    assert amended.leaves_quantity.amount == Decimal("0.6")
    assert amended.original_client_order_id == accepted.client_order_id
    assert amended.replacement_sequence == 1


def test_stale_replace_ack_does_not_restore_old_leaves() -> None:
    oms, _ = manager()
    accepted = accept_order(oms)
    request = ReplaceRequest(
        accepted.client_order_id,
        "client-order-1-r1",
        1,
        Quantity(Decimal("0.6")),
    )
    oms.request_replace(accepted.order_id, TimestampNs(120), request)
    oms.process_all()
    oms.acknowledge_replace(accepted.order_id, TimestampNs(130), request)
    oms.process_all()
    current = oms.order(accepted.order_id)
    stale = ReplaceRequest(
        accepted.original_client_order_id or accepted.client_order_id,
        "client-order-1-stale",
        1,
        Quantity(Decimal("1")),
    )
    oms.acknowledge_replace(accepted.order_id, TimestampNs(140), stale)
    oms.process_all()
    assert oms.order(accepted.order_id).leaves_quantity == current.leaves_quantity


def test_expiration_at_missing_next_open_is_terminal_without_fill() -> None:
    oms, ledger = manager()
    accepted = accept_order(oms)
    oms.expire(accepted.order_id, OPEN, "eligible open observation missing")
    oms.process_all()
    assert oms.order(accepted.order_id).state is OrderState.EXPIRED
    assert oms.fills == ()
    assert ledger.position(BTC) is None


def test_fill_idempotency_rejects_conflicting_duplicate() -> None:
    oms, _ = manager()
    accepted = accept_order(oms)
    fill = make_fill(accepted)
    idempotency = FillIdempotency()
    assert not idempotency.check(fill.fill)
    idempotency.commit(fill.fill)
    assert idempotency.check(fill.fill)
    changed = replace(fill.fill, fee=fill.fill.fee + Decimal("0.01"))
    with pytest.raises(ValueError, match="conflicting content"):
        idempotency.check(changed)


def test_state_machine_rejects_illegal_transition_and_keeps_terminal_state() -> None:
    oms, _ = manager()
    accepted = accept_order(oms)
    with pytest.raises(ValueError, match="invalid OMS transition"):
        transition_order(accepted, OmsAction.CANCEL_ACK)
    fill = make_fill(accepted)
    oms.schedule_fill(fill, identity())
    oms.process_all()
    completed = oms.order(accepted.order_id)
    assert transition_order(completed, OmsAction.CANCEL_REQUEST).state is OrderState.FILLED


def test_self_cross_guard_rejects_opposing_orders_at_same_open() -> None:
    oms, _ = manager()
    buy = intent("order-buy", OrderSide.BUY)
    sell = intent("order-sell", OrderSide.SELL)
    with pytest.raises(ValueError, match="opposing intents"):
        oms.validate_no_self_cross((buy, sell))


def test_snapshot_restores_order_history_and_fill_idempotency() -> None:
    oms, ledger = manager()
    accepted = accept_order(oms)
    fill = make_fill(accepted)
    oms.schedule_fill(fill, identity())
    oms.process_all()
    snapshot = oms.snapshot()
    restored = OrderManager(ledger, build_oms_scheduler(), snapshot)
    assert restored.orders == oms.orders
    assert restored.history == oms.history
    assert restored.fills == oms.fills
    assert restored.reconcile().passed


def test_missing_execution_provenance_is_rejected_before_order_creation() -> None:
    oms, _ = manager()
    invalid = replace(intent(), eligible_execution_timestamp_ns=None)
    oms.submit(invalid, DECISION)
    with pytest.raises(HandlerExecutionError):
        oms.process_all()


def test_combined_execution_checkpoint_restores_scheduler_oms_and_ledger() -> None:
    oms, ledger = manager()
    accepted = accept_order(oms)
    fill = make_fill(accepted)
    oms.schedule_fill(fill, identity())
    oms.process_all()
    checkpoint = oms.checkpoint()
    restored = OrderManager.restore(ledger.account, checkpoint)
    assert restored.orders == oms.orders
    assert restored.fills == oms.fills
    assert restored.ledger.state == ledger.state
    assert restored.reconcile().passed


def test_process_open_uses_declared_fill_model_and_exact_next_open() -> None:
    oms, ledger = manager()
    accepted = accept_order(oms)
    simulated = oms.process_open(accepted.order_id, price(), identity())
    assert simulated.execution_model_id == "NEXT_OPEN_ASSUMED_FULL_FILL"
    assert simulated.fill.fill_quantity.amount == Decimal("1")
    assert simulated.fill.fill_price.amount == Decimal("100.05")
    oms.process_all()
    assert oms.order(accepted.order_id).state is OrderState.FILLED
    assert ledger.position(BTC).quantity == Decimal("1")


def test_process_open_rejects_wrong_timestamp_without_fallback() -> None:
    oms, _ = manager()
    accepted = accept_order(oms)
    wrong = ExecutionPrice(Price(Decimal("99")), TimestampNs(199), REVISION, "wrong-open")
    with pytest.raises(ValueError, match="eligibility"):
        oms.process_open(accepted.order_id, wrong, identity())
    assert oms.fills == ()


def test_unsupported_order_type_is_rejected_with_structured_reason() -> None:
    oms, ledger = manager()
    limit = replace(intent(), order_type=OrderType.LIMIT, price_limit=Price(Decimal("100")))
    oms.submit(limit, DECISION)
    oms.process_all()
    order = oms.order(limit.order_id)
    assert order.state is OrderState.REJECTED
    assert oms.rejections[-1].code is RejectionCode.UNSUPPORTED_ORDER_TYPE
    assert ledger.state.ledger_sequence == 1


def test_insufficient_cash_fill_is_rejected_without_ledger_mutation() -> None:
    oms, ledger = manager()
    accepted = accept_order(oms)
    expensive = ExecutionPrice(
        Price(Decimal("10000")), OPEN, REVISION, "market-open-expensive"
    )
    oms.process_open(accepted.order_id, expensive, identity())
    oms.process_all()
    order = oms.order(accepted.order_id)
    assert order.state is OrderState.REJECTED
    assert oms.rejections[-1].code is RejectionCode.INSUFFICIENT_CASH
    assert ledger.state.ledger_sequence == 1
    assert ledger.position(BTC) is None
    assert oms.fills == ()


def test_insufficient_inventory_sell_is_rejected_without_ledger_mutation() -> None:
    oms, ledger = manager()
    sell = intent("order-sell", OrderSide.SELL)
    accepted = accept_order(oms, sell)
    oms.process_open(accepted.order_id, price(), identity())
    oms.process_all()
    assert oms.order(accepted.order_id).state is OrderState.REJECTED
    assert oms.rejections[-1].code is RejectionCode.INSUFFICIENT_INVENTORY
    assert ledger.state.ledger_sequence == 1


def test_explicit_rejection_retains_original_request_and_reason() -> None:
    oms, _ = manager()
    accepted = accept_order(oms)
    oms.reject(
        accepted.order_id,
        TimestampNs(120),
        "historical metadata became invalid",
        RejectionCode.UNKNOWN_HISTORICAL_CONSTRAINTS,
    )
    oms.process_all()
    assert oms.order(accepted.order_id).state is OrderState.REJECTED
    assert oms.rejections[-1].code is RejectionCode.UNKNOWN_HISTORICAL_CONSTRAINTS
    assert oms.rejections[-1].original_request_digest == sha256(
        __import__("momentum_research_lab.infrastructure.serialization", fromlist=["canonical_json_bytes"])
        .canonical_json_bytes(accepted.intent)
    ).hexdigest()


def test_execution_report_contains_weighted_average_fill_price() -> None:
    oms, _ = manager()
    accepted = accept_order(oms)
    fill = make_fill(accepted)
    oms.schedule_fill(fill, identity())
    oms.process_all()
    report = oms.execution_report(accepted.order_id)
    assert report.state is OrderState.FILLED
    assert report.average_fill_price == Price(Decimal("100.05"))
    assert report.leaves_quantity.amount == 0


def test_late_cancel_ack_is_audited_without_terminal_regression() -> None:
    oms, _ = manager()
    accepted = accept_order(oms)
    fill = make_fill(accepted)
    oms.schedule_fill(fill, identity())
    oms.process_all()
    history_before = len(oms.history)
    oms.acknowledge_cancel(accepted.order_id, OPEN)
    oms.process_all()
    assert oms.order(accepted.order_id).state is OrderState.FILLED
    assert len(oms.history) == history_before + 1
    assert "late cancel acknowledgment" in oms.history[-1].reason
