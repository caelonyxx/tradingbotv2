"""OMS lifecycle, deterministic fill, race, and ledger integration tests."""

from dataclasses import replace
from decimal import Decimal
from hashlib import sha256

import pytest

from momentum_research_lab.domain.enums import LiquidityFlag, OrderSide, OrderType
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
from momentum_research_lab.domain.orders import OrderIntent
from momentum_research_lab.domain.primitives import Currency, Money, Price, Quantity, TimestampNs
from momentum_research_lab.engine.errors import HandlerExecutionError
from momentum_research_lab.engine.events.payloads import OmsEventPayload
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
)
from momentum_research_lab.execution.oms.execution_reports import OmsExecutionReport
from momentum_research_lab.execution.oms.expiration import evaluate_expiration
from momentum_research_lab.execution.oms.fill_models import FillAllocation
from momentum_research_lab.execution.oms.fill_processing import build_simulated_fill
from momentum_research_lab.execution.oms.history import OrderHistory
from momentum_research_lab.execution.oms.idempotency import FillIdempotency
from momentum_research_lab.execution.oms.order_records import OrderRecord
from momentum_research_lab.execution.oms.reconciliation import reconcile_orders
from momentum_research_lab.execution.oms.rejection import OrderRejection, RejectionCode
from momentum_research_lab.execution.oms.state_machine import transition_order
from momentum_research_lab.execution.oms.transitions import next_state
from momentum_research_lab.execution.prices import ExecutionPrice
from momentum_research_lab.infrastructure.serialization import canonical_json_bytes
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
    expensive = ExecutionPrice(Price(Decimal("10000")), OPEN, REVISION, "market-open-expensive")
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
    assert (
        oms.rejections[-1].original_request_digest
        == sha256(canonical_json_bytes(accepted.intent)).hexdigest()
    )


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




def test_fill_model_metadata_and_invalid_allocations() -> None:
    accepted = accept_order(manager()[0])
    model = NextOpenAssumedFullFill()
    assert model.deterministic
    assert model.fill_quantity_policy == "FULL_ACCEPTED_LEAVES"
    assert model.price_reference_policy == "EXACT_NEXT_OPEN"
    assert model.failure_policy == "EXPIRE_WITHOUT_PRICE_FALLBACK"
    assert model.allocate(accepted).quantity == accepted.leaves_quantity
    with pytest.raises(ValueError, match="positive"):
        FillAllocation(Quantity(Decimal(0)), True)
    with pytest.raises(ValueError, match="positive"):
        CapacityLimitedFillModel(Quantity(Decimal(0)))
    empty = replace(
        accepted,
        leaves_quantity=Quantity(Decimal(0)),
        requested_quantity=accepted.cumulative_filled_quantity,
    )
    with pytest.raises(ValueError, match="no leaves"):
        model.allocate(empty)


def test_fill_processing_rejects_timestamp_revision_identity_and_quantity_mismatch() -> None:
    oms, _ = manager()
    accepted = accept_order(oms)
    engine = ExecutionCostEngine.from_execution_config(ExecutionConfig())
    allocation = FillAllocation(Quantity(Decimal("1")), True)
    with pytest.raises(ValueError, match="eligible next-open"):
        build_simulated_fill(
            accepted,
            allocation,
            ExecutionPrice(Price(Decimal("100")), TimestampNs(201), REVISION, "late-open"),
            identity(),
            engine,
            fill_sequence=1,
            model_id="M",
            model_version="1",
        )
    with pytest.raises(ValueError, match="dataset revision"):
        build_simulated_fill(
            accepted,
            allocation,
            ExecutionPrice(Price(Decimal("100")), OPEN, DatasetRevisionId("other-r1"), "wrong-rev"),
            identity(),
            engine,
            fill_sequence=1,
            model_id="M",
            model_version="1",
        )
    wrong_identity = replace(identity(), instrument_id=InstrumentId("ETHUSDT"))
    with pytest.raises(ValueError, match="instrument identity"):
        build_simulated_fill(
            accepted,
            allocation,
            price(),
            wrong_identity,
            engine,
            fill_sequence=1,
            model_id="M",
            model_version="1",
        )
    oversized = FillAllocation(Quantity(Decimal("2")), False)
    with pytest.raises(ValueError, match="exceeds"):
        build_simulated_fill(
            accepted,
            oversized,
            price(),
            identity(),
            engine,
            fill_sequence=1,
            model_id="M",
            model_version="1",
        )


def test_simulated_fill_rejects_inconsistent_cost_provenance() -> None:
    accepted = accept_order(manager()[0])
    fill = make_fill(accepted)
    with pytest.raises(ValueError, match="identity differ"):
        replace(fill, fill=replace(fill.fill, order_id=OrderId("other-order")))
    with pytest.raises(ValueError, match="quantity differ"):
        replace(fill, fill=replace(fill.fill, fill_quantity=Quantity(Decimal("0.5"))))
    with pytest.raises(ValueError, match="commission"):
        replace(fill, fill=replace(fill.fill, fee=fill.fill.fee + Decimal("1")))


def test_order_history_is_append_only_and_detects_conflicts() -> None:
    oms, _ = manager()
    accepted = accept_order(oms)
    transition = oms.history[-1]
    history = OrderHistory()
    history = history.append(transition)
    assert history.append(transition) == history
    assert history.for_order(str(accepted.order_id)) == (transition,)
    conflict = replace(transition, reason="different content")
    with pytest.raises(ValueError, match="conflicting content"):
        history.append(conflict)


def test_expiration_policy_respects_boundary_and_valid_open() -> None:
    accepted = accept_order(manager()[0])
    assert not evaluate_expiration(accepted, TimestampNs(199), valid_open_available=False).expired
    assert not evaluate_expiration(accepted, OPEN, valid_open_available=True).expired
    assert evaluate_expiration(accepted, OPEN, valid_open_available=False).expired
    assert not evaluate_expiration(
        replace(accepted, state=OrderState.FILLED), OPEN, valid_open_available=False
    ).expired


def test_state_machine_cancel_replace_and_terminal_semantics() -> None:
    accepted = accept_order(manager()[0])
    cancel_pending = transition_order(accepted, OmsAction.CANCEL_REQUEST)
    assert cancel_pending.state is OrderState.CANCEL_PENDING
    assert cancel_pending.cancel_requested
    assert transition_order(cancel_pending, OmsAction.CANCEL_ACK).state is OrderState.CANCELED
    cancel_rejected = transition_order(cancel_pending, OmsAction.CANCEL_REJECT)
    assert cancel_rejected.state is OrderState.ACKED
    replace_pending = replace(
        accepted,
        state=OrderState.REPLACE_PENDING,
        prior_state=OrderState.ACKED,
    )
    assert transition_order(replace_pending, OmsAction.REPLACE_REJECT).state is OrderState.ACKED
    with pytest.raises(ValueError, match="fill transitions"):
        transition_order(accepted, OmsAction.FILL)
    with pytest.raises(ValueError, match="invalid OMS transition"):
        transition_order(accepted, OmsAction.CANCEL_ACK)


def test_transition_table_handles_full_fill_and_terminal_states() -> None:
    assert next_state(OrderState.ACKED, OmsAction.FILL, fully_filled=True) is OrderState.FILLED
    assert next_state(OrderState.FILLED, OmsAction.CANCEL_REQUEST) is OrderState.FILLED
    assert next_state(OrderState.ACKED, OmsAction.EXPIRE) is OrderState.EXPIRED
    assert next_state(OrderState.PARTIALLY_FILLED, OmsAction.FILL) is OrderState.PARTIALLY_FILLED
    assert next_state(OrderState.CANCEL_PENDING, OmsAction.CANCEL_ACK) is OrderState.CANCELED
    assert next_state(OrderState.REPLACE_PENDING, OmsAction.REPLACE_ACK) is OrderState.ACKED
    with pytest.raises(ValueError, match="invalid OMS transition"):
        next_state(OrderState.NEW_PENDING, OmsAction.CANCEL_ACK)


def test_rejection_and_execution_report_validation() -> None:
    accepted = accept_order(manager()[0])
    with pytest.raises(ValueError, match="reason"):
        OrderRejection(accepted.order_id, RejectionCode.INVALID_PROPOSAL, " ", 1, "a" * 64)
    with pytest.raises(ValueError, match="timestamp"):
        OrderRejection(accepted.order_id, RejectionCode.INVALID_PROPOSAL, "bad", -1, "a" * 64)
    with pytest.raises(ValueError, match="SHA-256"):
        OrderRejection(accepted.order_id, RejectionCode.INVALID_PROPOSAL, "bad", 1, "bad")
    with pytest.raises(ValueError, match="quantity conservation"):
        OmsExecutionReport(
            accepted.order_id,
            OrderState.ACKED,
            Quantity(Decimal("1")),
            Quantity(Decimal("0.2")),
            Quantity(Decimal("0.7")),
            None,
            DECISION,
            TimestampNs(110),
        )
    with pytest.raises(ValueError, match="timestamp regressed"):
        OmsExecutionReport(
            accepted.order_id,
            OrderState.ACKED,
            Quantity(Decimal("1")),
            Quantity(Decimal(0)),
            Quantity(Decimal("1")),
            None,
            TimestampNs(110),
            DECISION,
        )


def test_reconciliation_detects_quantity_and_ledger_residuals() -> None:
    oms, ledger = manager()
    accepted = accept_order(oms)
    partial = replace(
        accepted,
        cumulative_filled_quantity=Quantity(Decimal("0.1")),
        leaves_quantity=Quantity(Decimal("0.9")),
    )
    result = reconcile_orders((partial,), (), ledger)
    assert not result.passed
    assert result.quantity_mismatches == (str(accepted.order_id),)
    fill = make_fill(accepted)
    result = reconcile_orders((accepted,), (fill,), ledger)
    assert not result.passed
    assert result.ledger_fill_mismatches == (str(fill.fill.fill_id),)
    assert result.cash_residual != 0
    assert result.fee_residual != 0
    assert result.inventory_residuals
    with pytest.raises(ValueError, match="duplicate fill IDs"):
        reconcile_orders((accepted,), (fill, fill))


def test_oms_payload_and_checkpoint_reject_invalid_contracts() -> None:
    with pytest.raises(ValueError, match="action"):
        OmsEventPayload("", DECISION)
    with pytest.raises(ValueError, match="requires an order intent"):
        OmsEventPayload("NEW", DECISION)
    with pytest.raises(ValueError, match="requires order ID"):
        OmsEventPayload("VALIDATED", DECISION)
    with pytest.raises(ValueError, match="requires a reason"):
        OmsEventPayload("REJECT", DECISION, order_id=OrderId("x"))
    oms, _ = manager()
    checkpoint = oms.checkpoint()
    with pytest.raises(ValueError, match="checkpoint version"):
        replace(checkpoint, schema_version=2)
    with pytest.raises(ValueError, match="account ID"):
        replace(checkpoint, account_id=" ")
    with pytest.raises(ValueError, match="unique and sorted"):
        replace(checkpoint, execution_model_ids=("z", "a"))
    with pytest.raises(ValueError, match="unique and sorted"):
        replace(checkpoint, dataset_revision_ids=("z", "a"))
    with pytest.raises(ValueError, match="configuration hashes"):
        replace(checkpoint, configuration_hashes=("z", "a"))
    snapshot = oms.snapshot()
    with pytest.raises(ValueError, match="snapshot version"):
        replace(snapshot, schema_version=2)


def test_order_record_and_transition_reject_invalid_invariants() -> None:
    accepted = accept_order(manager()[0])
    with pytest.raises(ValueError, match="client_order_id"):
        replace(accepted, client_order_id=" ")
    with pytest.raises(ValueError, match="proposal_id"):
        replace(accepted, proposal_id=" ")
    with pytest.raises(ValueError, match="idempotency_key"):
        replace(accepted, idempotency_key=" ")
    with pytest.raises(ValueError, match="original client"):
        replace(accepted, original_client_order_id=" ")
    with pytest.raises(ValueError, match="identity"):
        replace(accepted, instrument_id=InstrumentId("ETHUSDT"))
    with pytest.raises(ValueError, match="requested quantity"):
        replace(accepted, requested_quantity=Quantity(Decimal("2")))
    with pytest.raises(ValueError, match="replacement sequence"):
        replace(accepted, replacement_sequence=-1)
    with pytest.raises(ValueError, match="requires a reason"):
        replace(accepted, state=OrderState.REJECTED)
    item = manager()[0]
    item.submit(intent("order-transition"), DECISION)
    item.process_all()
    valid = item.history[-1]
    with pytest.raises(ValueError, match="nonempty"):
        replace(valid, transition_id=" ")
    with pytest.raises(ValueError, match="nonempty"):
        replace(valid, event_id=" ")
    with pytest.raises(ValueError, match="reason"):
        replace(valid, reason=" ")
    with pytest.raises(ValueError, match="version"):
        replace(valid, transition_version=2)
    with pytest.raises(ValueError, match="quantities"):
        replace(valid, filled_quantity_after=Decimal("-1"))


def test_snapshot_rejects_duplicate_orders_fills_and_wrong_schema() -> None:
    oms, _ = manager()
    accepted = accept_order(oms)
    snapshot = oms.snapshot()
    with pytest.raises(ValueError, match="snapshot version"):
        replace(snapshot, schema_version=2)
    with pytest.raises(ValueError, match="unique and sorted"):
        replace(snapshot, orders=(accepted, accepted))
    with pytest.raises(ValueError, match="fill IDs must be unique"):
        replace(snapshot, fill_digests=(("fill-a", "a" * 64), ("fill-a", "a" * 64)))
    with pytest.raises(ValueError, match="duplicate fill identity"):
        FillIdempotency((("fill-a", "a" * 64), ("fill-a", "a" * 64)))


def test_checkpoint_and_payload_contract_validation_branches() -> None:
    oms, _ = manager()
    checkpoint = oms.checkpoint()
    with pytest.raises(ValueError, match="ledger account identity"):
        replace(checkpoint, account_id="another-account")
    with pytest.raises(ValueError, match="requires fill and instrument"):
        OmsEventPayload("FILL", OPEN, order_id=OrderId("x"))
    with pytest.raises(ValueError, match="replacement details"):
        OmsEventPayload("REPLACE_REQUEST", OPEN, order_id=OrderId("x"))
    with pytest.raises(ValueError, match="recovery event"):
        OmsEventPayload("EXPIRE", OPEN, order_id=OrderId("x"))


def test_cancel_and_replace_rejections_restore_working_order() -> None:
    oms, _ = manager()
    accepted = accept_order(oms)
    oms.request_cancel(accepted.order_id, TimestampNs(120))
    oms.process_all()
    oms.reject_cancel(accepted.order_id, TimestampNs(130), "venue rejected cancel")
    oms.process_all()
    assert oms.order(accepted.order_id).state is OrderState.ACKED
    request = ReplaceRequest(
        accepted.client_order_id, "client-order-1-r1", 1, Quantity(Decimal("0.5"))
    )
    oms.request_replace(accepted.order_id, TimestampNs(140), request)
    oms.process_all()
    oms.reject_replace(accepted.order_id, TimestampNs(150), "venue rejected replace")
    oms.process_all()
    assert oms.order(accepted.order_id).state is OrderState.ACKED
    assert oms.order(accepted.order_id).pending_replace is None


def test_stale_replace_ack_is_audited_and_does_not_mutate_leaves() -> None:
    oms, _ = manager()
    accepted = accept_order(oms)
    request = ReplaceRequest(
        accepted.client_order_id, "client-order-1-r1", 1, Quantity(Decimal("0.5"))
    )
    oms.request_replace(accepted.order_id, TimestampNs(120), request)
    oms.process_all()
    oms.acknowledge_replace(accepted.order_id, TimestampNs(130), request)
    oms.process_all()
    current = oms.order(accepted.order_id)
    history_count = len(oms.history)
    oms.acknowledge_replace(accepted.order_id, TimestampNs(140), request)
    oms.process_all()
    assert oms.order(accepted.order_id).leaves_quantity == current.leaves_quantity
    assert len(oms.history) == history_count + 1
    assert "stale" in oms.history[-1].reason


def test_orphan_and_unknown_reconcile_are_not_terminal_success() -> None:
    oms, _ = manager()
    accepted = accept_order(oms)
    oms.mark_orphaned(accepted.order_id, TimestampNs(120), "missing broker state")
    oms.process_all()
    assert oms.order(accepted.order_id).state is OrderState.ORPHANED
    oms.require_reconciliation(
        accepted.order_id, TimestampNs(130), "manual reconciliation required"
    )
    oms.process_all()
    assert oms.order(accepted.order_id).state is OrderState.UNKNOWN_RECONCILE


def test_expiration_cannot_precede_eligible_open() -> None:
    oms, _ = manager()
    accepted = accept_order(oms)
    with pytest.raises(ValueError, match="boundary has not arrived"):
        oms.expire(accepted.order_id, TimestampNs(199), "missing open")


def test_process_open_rejects_revision_and_default_model_mismatch() -> None:
    oms, _ = manager()
    custom = replace(intent(), execution_model_id="CUSTOM_MODEL")
    accepted = accept_order(oms, custom)
    with pytest.raises(ValueError, match="model identity"):
        oms.process_open(accepted.order_id, price(), identity())
    wrong_revision = ExecutionPrice(
        Price(Decimal("100")), OPEN, DatasetRevisionId("other-revision"), "other-open"
    )
    with pytest.raises(ValueError, match="revision"):
        oms.process_open(accepted.order_id, wrong_revision, identity())


def test_schedule_rejects_blank_delivery_and_unknown_order_lookup() -> None:
    oms, _ = manager()
    with pytest.raises(ValueError, match="delivery ID"):
        oms.schedule(OmsAction.NEW, DECISION, order_intent=intent(), delivery_id=" ")
    with pytest.raises(KeyError, match="unknown OMS order"):
        oms.order(OrderId("missing"))


def test_snapshot_preserves_structured_rejections() -> None:
    oms, _ = manager()
    limit = replace(intent(), order_type=OrderType.LIMIT, price_limit=Price(Decimal("100")))
    oms.submit(limit, DECISION)
    oms.process_all()
    snapshot = oms.snapshot()
    restored = OrderManager(oms.ledger, build_oms_scheduler(), snapshot)
    assert restored.rejections == oms.rejections
    assert restored.order(limit.order_id).state is OrderState.REJECTED


def test_execution_report_uses_latest_transition_for_its_order() -> None:
    oms, _ = manager()
    first = accept_order(oms)
    second = intent("order-2")
    oms.submit(second, TimestampNs(120))
    oms.process_all()
    oms.validate(second.order_id, TimestampNs(130))
    oms.process_all()
    report = oms.execution_report(first.order_id)
    assert report.updated_at_ns == TimestampNs(110)


def test_batch_submission_prevents_self_cross_and_orders_sells_first() -> None:
    oms, _ = manager()
    buy = intent("order-buy", OrderSide.BUY)
    sell = intent("order-sell", OrderSide.SELL)
    with pytest.raises(ValueError, match="opposing intents"):
        oms.submit_batch((buy, sell), DECISION)
    assert oms.orders == ()
    buy_a = intent("order-buy-a", OrderSide.BUY)
    buy_b = intent("order-buy-b", OrderSide.BUY)
    events = oms.submit_batch((buy_b, buy_a), DECISION)
    assert len(events) == 2
    oms.process_all()
    assert tuple(item.order_id for item in oms.orders) == (
        buy_a.order_id,
        buy_b.order_id,
    )


def test_fill_wrapper_rejects_each_provenance_mismatch() -> None:
    accepted = accept_order(manager()[0])
    fill = make_fill(accepted)
    with pytest.raises(ValueError, match="model identity"):
        replace(fill, execution_model_id=" ")
    with pytest.raises(ValueError, match="model identity"):
        replace(fill, execution_model_version=" ")
    with pytest.raises(ValueError, match="idempotency key"):
        replace(fill, idempotency_key=" ")
    with pytest.raises(ValueError, match="fill identity"):
        replace(fill, cost_report=replace(fill.cost_report, fill_id=FillId("other-fill")))
    with pytest.raises(ValueError, match="order identity"):
        replace(fill, cost_report=replace(fill.cost_report, order_id=OrderId("other-order")))
    with pytest.raises(ValueError, match="quantity differ"):
        replace(
            fill,
            cost_report=replace(fill.cost_report, fill_quantity=Quantity(Decimal("0.5"))),
        )
    with pytest.raises(ValueError, match="price differ"):
        replace(
            fill,
            cost_report=replace(fill.cost_report, fill_price=Price(Decimal("99"))),
        )
    with pytest.raises(ValueError, match="TAKER"):
        replace(fill, fill=replace(fill.fill, liquidity_flag=LiquidityFlag.UNKNOWN))


def test_fill_processing_rejects_missing_decision_price_and_invalid_model_identity() -> None:
    accepted = accept_order(manager()[0])
    missing_reference = replace(
        accepted,
        intent=replace(accepted.intent, decision_reference_price=None),
    )
    engine = ExecutionCostEngine.from_execution_config(ExecutionConfig())
    with pytest.raises(ValueError, match="decision reference"):
        build_simulated_fill(
            missing_reference,
            FillAllocation(Quantity(Decimal("1")), True),
            price(),
            identity(),
            engine,
            fill_sequence=1,
            model_id="MODEL",
            model_version="1",
        )
    with pytest.raises(ValueError, match="fill sequence"):
        build_simulated_fill(
            accepted,
            FillAllocation(Quantity(Decimal("1")), True),
            price(),
            identity(),
            engine,
            fill_sequence=0,
            model_id="MODEL",
            model_version="1",
        )


def test_fill_rejection_for_minimum_notional_and_missing_quantity_step() -> None:
    oms, ledger = manager()
    minimum = replace(intent(), minimum_notional=Decimal("1000"))
    accepted = accept_order(oms, minimum)
    oms.process_open(accepted.order_id, price(), identity())
    oms.process_all()
    assert oms.order(accepted.order_id).state is OrderState.REJECTED
    assert oms.rejections[-1].code is RejectionCode.BELOW_MINIMUM_NOTIONAL
    assert ledger.position(BTC) is None

    oms2, ledger2 = manager()
    no_step = replace(intent("order-no-step"), quantity_step=None)
    accepted2 = accept_order(oms2, no_step)
    oms2.process_open(accepted2.order_id, price(), identity())
    oms2.process_all()
    assert oms2.order(accepted2.order_id).state is OrderState.REJECTED
    assert oms2.rejections[-1].code is RejectionCode.INVALID_QUANTITY_STEP
    assert ledger2.position(BTC) is None


def test_fill_event_wrong_identity_is_structured_rejection() -> None:
    oms, ledger = manager()
    accepted = accept_order(oms)
    simulated = make_fill(accepted)
    wrong = replace(identity(), instrument_id=InstrumentId("ETHUSDT"))
    oms.schedule_fill(simulated, wrong, delivery_id="wrong-identity")
    oms.process_all()
    assert oms.order(accepted.order_id).state is OrderState.REJECTED
    assert oms.rejections[-1].code is RejectionCode.INVALID_INSTRUMENT
    assert ledger.position(BTC) is None


def test_duplicate_order_identity_and_invalid_replace_ack_are_fail_closed() -> None:
    oms, _ = manager()
    accepted = accept_order(oms)
    oms.submit(accepted.intent, TimestampNs(120))
    with pytest.raises(HandlerExecutionError):
        oms.process_all()
    assert oms.order(accepted.order_id).state is OrderState.ACKED
    oms2, _ = manager()
    accepted2 = accept_order(oms2)
    oms2.acknowledge_replace(
        accepted2.order_id,
        TimestampNs(130),
        None,  # type: ignore[arg-type]
    )
    oms2.process_all()
    assert "mismatched" in oms2.history[-1].reason


def test_fill_model_rejects_unsupported_order_type() -> None:
    accepted = accept_order(manager()[0])
    limit_intent = replace(
        accepted.intent, order_type=OrderType.LIMIT, price_limit=Price(Decimal("100"))
    )
    limit_order = replace(accepted, intent=limit_intent)
    with pytest.raises(ValueError, match="does not support"):
        NextOpenAssumedFullFill().allocate(limit_order)


def test_execution_report_rejected_state_requires_reason() -> None:
    accepted = accept_order(manager()[0])
    with pytest.raises(ValueError, match="requires a reason"):
        OmsExecutionReport(
            accepted.order_id,
            OrderState.REJECTED,
            accepted.requested_quantity,
            accepted.cumulative_filled_quantity,
            accepted.leaves_quantity,
            None,
            accepted.created_at_ns,
            accepted.created_at_ns,
        )


def test_order_manager_snapshot_restore_rejects_invalid_fill_record_type() -> None:
    oms, ledger = manager()
    snapshot = replace(oms.snapshot(), fill_records=("not-a-fill",))
    with pytest.raises(TypeError, match="invalid simulated fill"):
        OrderManager(ledger, build_oms_scheduler(), snapshot)


def test_identical_event_streams_produce_identical_oms_ledger_and_scheduler_snapshots() -> None:
    first, first_ledger = manager()
    second, second_ledger = manager()
    for oms in (first, second):
        accepted = accept_order(oms)
        oms.process_open(accepted.order_id, price(), identity())
        oms.process_all()
    assert first.snapshot() == second.snapshot()
    assert first_ledger.state == second_ledger.state
    assert first.scheduler.snapshot() == second.scheduler.snapshot()
    assert first.checkpoint() == second.checkpoint()


def test_interrupted_commit_recovers_ledger_applied_fill_without_double_booking() -> None:
    oms, ledger = manager()
    accepted = accept_order(oms)
    simulated = make_fill(accepted)
    ledger.apply_fill(
        simulated.fill,
        identity(),
        source_reference=f"oms:{simulated.execution_model_id}",
        event_id="interrupted-commit",
    )
    sequence = ledger.state.ledger_sequence
    oms.schedule_fill(simulated, identity(), delivery_id="replay-after-ledger-commit")
    oms.process_all()
    assert ledger.state.ledger_sequence == sequence
    assert oms.order(accepted.order_id).state is OrderState.FILLED
    assert oms.fills == (simulated,)
    assert oms.reconcile().passed


def test_terminal_order_cannot_be_regressed_by_recovery_marker() -> None:
    oms, _ = manager()
    accepted = accept_order(oms)
    oms.process_open(accepted.order_id, price(), identity())
    oms.process_all()
    oms.mark_orphaned(accepted.order_id, TimestampNs(210), "late recovery marker")
    oms.process_all()
    assert oms.order(accepted.order_id).state is OrderState.FILLED
    assert "ignored for terminal" in oms.history[-1].reason


def test_checkpoint_provenance_mismatches_fail_closed() -> None:
    oms, _ = manager()
    checkpoint = oms.checkpoint()
    with pytest.raises(ValueError, match="execution model provenance"):
        replace(checkpoint, execution_model_ids=("OTHER",))
    with pytest.raises(ValueError, match="dataset revision provenance"):
        replace(checkpoint, dataset_revision_ids=("other",))
    with pytest.raises(ValueError, match="configuration provenance"):
        replace(checkpoint, configuration_hashes=("other",))


def test_capacity_fill_model_rejects_unsupported_type_and_zero_leaves() -> None:
    accepted = accept_order(manager()[0])
    model = CapacityLimitedFillModel(Quantity(Decimal("2")))
    limit_intent = replace(
        accepted.intent, order_type=OrderType.LIMIT, price_limit=Price(Decimal("100"))
    )
    with pytest.raises(ValueError, match="does not support"):
        model.allocate(replace(accepted, intent=limit_intent))
    empty = replace(
        accepted,
        leaves_quantity=Quantity(Decimal(0)),
        requested_quantity=accepted.cumulative_filled_quantity,
    )
    with pytest.raises(ValueError, match="no leaves"):
        model.allocate(empty)


def test_fill_processing_rejects_blank_model_identity() -> None:
    accepted = accept_order(manager()[0])
    with pytest.raises(ValueError, match="model identity"):
        build_simulated_fill(
            accepted,
            FillAllocation(Quantity(Decimal("1")), True),
            price(),
            identity(),
            ExecutionCostEngine.from_execution_config(ExecutionConfig()),
            fill_sequence=1,
            model_id=" ",
            model_version="1",
        )


def test_fill_idempotency_commit_rejects_conflicting_reuse() -> None:
    accepted = accept_order(manager()[0])
    fill = make_fill(accepted).fill
    idempotency = FillIdempotency()
    idempotency.commit(fill)
    changed = replace(fill, fee=fill.fee + Decimal("0.01"))
    with pytest.raises(ValueError, match="conflicting content"):
        idempotency.commit(changed)


def test_restore_rejects_account_mismatch_and_inconsistent_oms_snapshot() -> None:
    oms, ledger = manager()
    accepted = accept_order(oms)
    checkpoint = oms.checkpoint()
    other_account = PortfolioAccount(
        "other-account", USDT, Money(Decimal("10000"), USDT), TimestampNs(1), CONFIG_HASH
    )
    with pytest.raises(ValueError, match="account identity mismatch"):
        OrderManager.restore(other_account, checkpoint)
    inconsistent = replace(
        oms.snapshot(),
        orders=(
            replace(
                accepted,
                cumulative_filled_quantity=Quantity(Decimal("0.1")),
                leaves_quantity=Quantity(Decimal("0.9")),
            ),
        ),
    )
    with pytest.raises(ValueError, match="does not reconcile"):
        OrderManager(ledger, build_oms_scheduler(), inconsistent)


def test_submit_batch_rejects_duplicate_order_ids() -> None:
    oms, _ = manager()
    item = intent("duplicate-order")
    with pytest.raises(ValueError, match="duplicate order IDs"):
        oms.submit_batch((item, item), DECISION)
    assert oms.orders == ()


def test_new_order_requires_pinned_dataset_revision() -> None:
    oms, _ = manager()
    missing_revision = replace(intent(), dataset_revision_id=None)
    oms.submit(missing_revision, DECISION)
    with pytest.raises(HandlerExecutionError):
        oms.process_all()


def test_fill_rejects_wrong_identity_timestamp_revision_and_order_state() -> None:
    oms, _ = manager()
    accepted = accept_order(oms)
    simulated = make_fill(accepted)

    wrong_instrument = replace(
        simulated,
        fill=replace(simulated.fill, instrument_id=InstrumentId("ETHUSDT")),
    )
    oms.schedule_fill(wrong_instrument, identity(), delivery_id="wrong-instrument")
    with pytest.raises(HandlerExecutionError):
        oms.process_all()

    oms2, _ = manager()
    accepted2 = accept_order(oms2)
    simulated2 = make_fill(accepted2)
    wrong_timestamp = replace(
        simulated2,
        fill=replace(simulated2.fill, execution_ts_ns=TimestampNs(201)),
    )
    oms2.schedule_fill(wrong_timestamp, identity(), delivery_id="wrong-time")
    with pytest.raises(HandlerExecutionError):
        oms2.process_all()

    oms3, _ = manager()
    accepted3 = accept_order(oms3)
    simulated3 = make_fill(accepted3)
    wrong_revision = replace(simulated3, dataset_revision_id=DatasetRevisionId("wrong-revision"))
    oms3.schedule_fill(wrong_revision, identity(), delivery_id="wrong-revision")
    with pytest.raises(HandlerExecutionError):
        oms3.process_all()


def test_fill_rejects_wrong_side_and_excess_leaves() -> None:
    oms, _ = manager()
    accepted = accept_order(oms)
    simulated = make_fill(accepted)
    wrong_side = replace(
        simulated,
        fill=replace(simulated.fill, side=OrderSide.SELL),
    )
    oms.schedule_fill(wrong_side, identity(), delivery_id="wrong-side")
    with pytest.raises(HandlerExecutionError):
        oms.process_all()

    oms2, _ = manager()
    accepted2 = accept_order(oms2)
    partial = make_fill(
        accepted2,
        Decimal("0.4"),
        1,
        CapacityLimitedFillModel(Quantity(Decimal("0.4"))),
    )
    oms2.schedule_fill(partial, identity())
    oms2.process_all()
    oversized = make_fill(accepted2, Decimal("1"), 2)
    oms2.schedule_fill(oversized, identity())
    with pytest.raises(HandlerExecutionError):
        oms2.process_all()


def test_fill_rejects_wrong_quote_currency() -> None:
    oms, ledger = manager()
    accepted = accept_order(oms)
    simulated = make_fill(accepted)
    wrong_quote = replace(identity(), quote_currency=Currency("USD"))
    oms.schedule_fill(simulated, wrong_quote, delivery_id="wrong-quote")
    oms.process_all()
    assert oms.order(accepted.order_id).state is OrderState.REJECTED
    assert oms.rejections[-1].code is RejectionCode.INVALID_ACCOUNT_CURRENCY
    assert ledger.position(BTC) is None


def test_conflicting_ledger_fill_id_is_an_integrity_failure() -> None:
    oms, ledger = manager()
    accepted = accept_order(oms)
    original = make_fill(accepted)
    ledger.apply_fill(
        original.fill,
        identity(),
        source_reference="test-precommit",
        event_id="precommit-event",
    )
    changed_price = Price(Decimal("101"))
    conflicting_fill = replace(original.fill, fill_price=changed_price)
    conflicting_report = replace(original.cost_report, fill_price=changed_price)
    conflicting = replace(original, fill=conflicting_fill, cost_report=conflicting_report)
    oms.schedule_fill(conflicting, identity(), delivery_id="conflicting-replay")
    with pytest.raises(HandlerExecutionError):
        oms.process_all()


def test_transition_reject_recovery_and_terminal_reject_branches() -> None:
    assert (
        next_state(OrderState.CANCEL_PENDING, OmsAction.CANCEL_REJECT, fully_filled=True)
        is OrderState.FILLED
    )
    assert (
        next_state(OrderState.REPLACE_PENDING, OmsAction.REPLACE_REJECT, fully_filled=True)
        is OrderState.FILLED
    )


def test_replace_ack_with_non_monotonic_sequence_is_audited() -> None:
    oms, _ = manager()
    accepted = accept_order(oms)
    request = ReplaceRequest(
        accepted.client_order_id, "client-order-1-r1", 1, Quantity(Decimal("0.5"))
    )
    oms.request_replace(accepted.order_id, TimestampNs(120), request)
    oms.process_all()
    oms._orders[accepted.order_id] = replace(oms.order(accepted.order_id), replacement_sequence=1)
    count = len(oms.history)
    oms.acknowledge_replace(accepted.order_id, TimestampNs(130), request)
    oms.process_all()
    assert oms.order(accepted.order_id).leaves_quantity == accepted.leaves_quantity
    assert len(oms.history) == count + 1
    assert "non-monotonic" in oms.history[-1].reason


def test_replace_cannot_increase_leaves_quantity() -> None:
    oms, _ = manager()
    accepted = accept_order(oms)
    request = ReplaceRequest(
        accepted.client_order_id, "client-order-1-r1", 1, Quantity(Decimal("2"))
    )
    oms.request_replace(accepted.order_id, TimestampNs(120), request)
    with pytest.raises(HandlerExecutionError):
        oms.process_all()
    assert oms.order(accepted.order_id).state is OrderState.ACKED


def test_fill_for_terminal_order_is_rejected_without_state_regression() -> None:
    oms, _ = manager()
    accepted = accept_order(oms)
    original = make_fill(accepted)
    oms.schedule_fill(original, identity())
    oms.process_all()
    other_id = FillId(sha256(b"second-fill-after-terminal").hexdigest())
    altered_fill = replace(original.fill, fill_id=other_id)
    altered_report = replace(original.cost_report, fill_id=other_id)
    late_fill = replace(original, fill=altered_fill, cost_report=altered_report)
    oms.schedule_fill(late_fill, identity(), delivery_id="late-fill")
    with pytest.raises(HandlerExecutionError):
        oms.process_all()
    assert oms.order(accepted.order_id).state is OrderState.FILLED


def test_fill_for_another_order_is_rejected() -> None:
    oms, _ = manager()
    accepted = accept_order(oms)
    original = make_fill(accepted)
    other_order = OrderId("other-order")
    altered_fill = replace(original.fill, order_id=other_order)
    altered_report = replace(original.cost_report, order_id=other_order)
    wrong_order_fill = replace(original, fill=altered_fill, cost_report=altered_report)
    oms.schedule_fill(wrong_order_fill, identity(), delivery_id="wrong-order")
    with pytest.raises(HandlerExecutionError):
        oms.process_all()


def test_realized_pnl_reconciles_after_buy_and_sell_fills() -> None:
    oms, ledger = manager()
    buy = intent("order-buy", OrderSide.BUY)
    sell = intent("order-sell", OrderSide.SELL)
    oms.submit(buy, DECISION)
    oms.submit(sell, DECISION)
    oms.process_all()
    oms.validate(buy.order_id, TimestampNs(110))
    oms.validate(sell.order_id, TimestampNs(110))
    oms.process_all()
    oms.process_open(buy.order_id, price(), identity())
    oms.process_all()
    sell_open = ExecutionPrice(Price(Decimal("110")), OPEN, REVISION, "market-open-sell")
    oms.process_open(sell.order_id, sell_open, identity())
    oms.process_all()
    assert ledger.position(BTC).quantity == 0
    assert ledger.state.realized_pnl > 0
    result = oms.reconcile()
    assert result.passed
    assert result.pnl_residual == 0


def test_reconciliation_detects_same_fill_id_with_different_content() -> None:
    oms, ledger = manager()
    accepted = accept_order(oms)
    original = make_fill(accepted)
    ledger.apply_fill(
        original.fill,
        identity(),
        source_reference="reconciliation-test",
        event_id="reconciliation-fill",
    )
    changed_price = Price(Decimal("101"))
    conflicting = replace(
        original,
        fill=replace(original.fill, fill_price=changed_price),
        cost_report=replace(original.cost_report, fill_price=changed_price),
    )
    result = reconcile_orders((accepted,), (conflicting,), ledger)
    assert result.ledger_fill_mismatches == (str(original.fill.fill_id),)
    assert not result.passed


def test_combined_checkpoint_replays_pending_fill_event_exactly_once() -> None:
    oms, ledger = manager()
    accepted = accept_order(oms)
    simulated = make_fill(accepted)
    oms.schedule_fill(simulated, identity())
    checkpoint = oms.checkpoint()
    restored = OrderManager.restore(ledger.account, checkpoint)
    assert restored.order(accepted.order_id).state is OrderState.ACKED
    restored.process_all()
    assert restored.order(accepted.order_id).state is OrderState.FILLED
    assert restored.ledger.position(BTC).quantity == Decimal("1")
    assert restored.reconcile().passed


def test_cross_account_order_intents_are_rejected_before_execution() -> None:
    oms, _ = manager()
    foreign = replace(intent(), account_id="different-account")
    oms.submit(foreign, DECISION)
    oms.process_all()
    assert oms.order(foreign.order_id).state is OrderState.REJECTED
    assert oms.rejections[-1].code is RejectionCode.INVALID_PROPOSAL

    oms2, _ = manager()
    with pytest.raises(ValueError, match="another account"):
        oms2.submit_batch((foreign,), DECISION)
    assert oms2.orders == ()
