"""Property tests for deterministic OMS quantity and idempotency invariants."""

from decimal import Decimal
from hashlib import sha256

from hypothesis import given, settings
from hypothesis import strategies as st

from momentum_research_lab.domain.enums import OrderSide, OrderType
from momentum_research_lab.domain.identifiers import (
    DatasetRevisionId,
    FillId,
    InstrumentId,
    OrderId,
    RunId,
    StrategyId,
)
from momentum_research_lab.domain.orders import Fill, OrderIntent
from momentum_research_lab.domain.primitives import Currency, Price, Quantity, TimestampNs
from momentum_research_lab.execution.oms.fill_models import (
    DeterministicPartialFillModel,
    FillModelContext,
)
from momentum_research_lab.execution.oms.idempotency import FillIdempotencyLedger
from momentum_research_lab.execution.oms.models import OrderRecord, OrderState
from momentum_research_lab.execution.oms.state_machine import OrderStateMachine
from momentum_research_lab.execution.prices import ExecutionPrice


def _intent(quantity: Decimal) -> OrderIntent:
    return OrderIntent(
        OrderId("property-order"),
        InstrumentId("BTC-USDT"),
        OrderSide.BUY,
        OrderType.MARKET,
        Quantity(quantity),
        TimestampNs(10),
        StrategyId("property-strategy"),
        RunId("property-run"),
        account_id="property-account",
        proposal_id="a" * 64,
        decision_reference_price=Price(Decimal("100")),
        eligible_execution_timestamp_ns=TimestampNs(20),
        quantity_step=Quantity(Decimal("1")),
        metadata_revision_id="metadata-r1",
        execution_model_id="FIXTURE_CAPACITY_LIMITED",
        configuration_hash="b" * 64,
        dataset_revision_id=DatasetRevisionId("revision-1"),
        idempotency_key="c" * 64,
        minimum_quantity=Quantity(Decimal("1")),
    )


@given(
    accepted=st.integers(min_value=1, max_value=10000),
    filled=st.integers(min_value=0, max_value=10000),
)
@settings(max_examples=100, deadline=None)
def test_order_quantity_conservation_property(accepted: int, filled: int) -> None:
    if filled > accepted:
        return
    accepted_quantity = Quantity(Decimal(accepted))
    filled_quantity = Quantity(Decimal(filled))
    leaves_quantity = Quantity(Decimal(accepted - filled))
    state = (
        OrderState.ACKED
        if filled == 0
        else OrderState.FILLED
        if filled == accepted
        else OrderState.PARTIALLY_FILLED
    )
    record = OrderRecord(
        _intent(Decimal(accepted)),
        "client-property",
        None,
        state,
        accepted_quantity,
        filled_quantity,
        leaves_quantity,
        TimestampNs(11),
        TimestampNs(20),
        fill_ids=() if filled == 0 else ("fill-property",),
        average_fill_price=None if filled == 0 else Price(Decimal("100")),
    )
    assert record.accepted_quantity.amount == (
        record.cumulative_filled_quantity.amount + record.leaves_quantity.amount
    )
    assert record.leaves_quantity.amount >= 0


@given(
    accepted=st.integers(min_value=1, max_value=10000),
    parts=st.lists(st.integers(min_value=1, max_value=1000), min_size=1, max_size=5),
)
@settings(max_examples=100, deadline=None)
def test_partial_fill_model_never_exceeds_explicit_capacity(
    accepted: int, parts: list[int]
) -> None:
    total = sum(parts)
    if total > accepted:
        return
    quantity = Decimal(accepted)
    intent = _intent(quantity)
    record = OrderRecord(
        intent,
        "client-property",
        None,
        OrderState.ACKED,
        Quantity(quantity),
        Quantity(Decimal(0)),
        Quantity(quantity),
        TimestampNs(11),
        TimestampNs(11),
    )
    model = DeterministicPartialFillModel(tuple(Decimal(item) for item in parts))
    context = FillModelContext(
        record,
        ExecutionPrice(
            Price(Decimal("100")),
            TimestampNs(20),
            DatasetRevisionId("revision-1"),
            "open-property",
        ),
    )
    slices = model.generate(context)
    assert sum((item.quantity.amount for item in slices), Decimal(0)) == Decimal(total)
    assert (
        sum((item.quantity.amount for item in slices), Decimal(0)) <= record.leaves_quantity.amount
    )


@given(quantity=st.integers(min_value=1, max_value=100000))
@settings(max_examples=100, deadline=None)
def test_fill_idempotency_registry_is_stable_under_repeated_delivery(quantity: int) -> None:
    fill = Fill(
        FillId(sha256(f"fill:{quantity}".encode()).hexdigest()),
        OrderId("property-order"),
        InstrumentId("BTC-USDT"),
        OrderSide.BUY,
        Quantity(Decimal(quantity)),
        Price(Decimal("100")),
        Decimal("0.1"),
        Currency("USDT"),
        TimestampNs(20),
    )
    registry = FillIdempotencyLedger()
    assert registry.register(fill)
    assert not registry.register(fill)
    restored = FillIdempotencyLedger.restore(registry.entries)
    assert not restored.register(fill)


def test_every_declared_state_machine_edge_is_executable() -> None:
    table = OrderStateMachine.transition_table()
    assert table
    for current, event, expected in table:
        assert OrderStateMachine.supports(current, event)
        assert OrderStateMachine.transition(current, event) is expected
