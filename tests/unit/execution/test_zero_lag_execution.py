"""A decision available exactly at a UTC daily open fills at that open."""

from dataclasses import replace
from decimal import Decimal

import pytest

from momentum_research_lab.domain.enums import SignalDirection
from momentum_research_lab.domain.identifiers import (
    DatasetId,
    DatasetRevisionId,
    InstrumentId,
    RunId,
    StrategyId,
    VenueId,
)
from momentum_research_lab.domain.instruments import (
    InstrumentConstraints,
    InstrumentIdentity,
    InstrumentMetadataRecord,
    InstrumentStatus,
)
from momentum_research_lab.domain.primitives import Currency, Money, Price, Quantity, TimestampNs
from momentum_research_lab.domain.signals import StrategySignal
from momentum_research_lab.engine.events.dispatcher import EventBus
from momentum_research_lab.engine.events.registry import build_default_event_registry
from momentum_research_lab.engine.scheduler.event_queue import EventQueue
from momentum_research_lab.engine.scheduler.scheduler import EventScheduler
from momentum_research_lab.execution.config import ExecutionConfig
from momentum_research_lab.execution.execution_batches import build_execution_batch
from momentum_research_lab.execution.oms import (
    NextOpenAssumedFullFill,
    OrderManager,
    OrderRejectionCode,
    OrderState,
)
from momentum_research_lab.execution.planner import RebalancePlanner, dataset_revision_reference
from momentum_research_lab.execution.prices import DecisionPrice, ExecutionPrice
from momentum_research_lab.features.validity import FeatureValidityStatus
from momentum_research_lab.portfolio.account import PortfolioAccount
from momentum_research_lab.portfolio.ledger import PortfolioLedger
from momentum_research_lab.portfolio.snapshots import build_snapshot
from momentum_research_lab.portfolio.valuation import ValuationMark
from momentum_research_lab.strategies.multi_instrument import (
    MultiInstrumentProposalEngine,
    UniverseInstrument,
)
from momentum_research_lab.strategies.results import StrategyDecision

DAY = 86_400_000_000_000
USDT = Currency("USDT")
REVISION = DatasetRevisionId("r1")
DATASET = DatasetId("daily-bars")
BTC = InstrumentIdentity(
    InstrumentId("BTCUSDT"),
    VenueId("binance_spot"),
    "BTCUSDT",
    Currency("BTC"),
    USDT,
    "SPOT",
)
METADATA = InstrumentMetadataRecord(
    instrument_id=BTC.instrument_id,
    valid_from_ns=TimestampNs(0),
    valid_to_ns=None,
    as_of_ingest_ns=TimestampNs(100),
    revision_id="metadata-btc",
    status=InstrumentStatus.ACTIVE,
    source_id="fixture",
    constraints=InstrumentConstraints(
        market_quantity_step=Quantity(Decimal("0.001")),
        market_minimum_quantity=Quantity(Decimal("0.001")),
        minimum_notional=Decimal("10"),
        market_maximum_quantity=Quantity(Decimal("100000")),
    ),
    knowledge_ts_ns=TimestampNs(100),
    revision_seq=1,
    historical_evidence=True,
    listing_at_ns=TimestampNs(0),
)


class Registry:
    def lookup(self, instrument_id, **_):
        return METADATA


def make_manager() -> OrderManager:
    registry = build_default_event_registry()
    scheduler = EventScheduler(EventBus(registry), EventQueue(registry))
    account = PortfolioAccount(
        "paper", USDT, Money(Decimal("10000"), USDT), TimestampNs(1), "d" * 64
    )
    return OrderManager(
        PortfolioLedger(account),
        scheduler,
        lambda _: BTC,
        fill_model=NextOpenAssumedFullFill(),
    )


def plan_at(manager: OrderManager, day: int, direction: SignalDirection):
    """Decide and execute at the same midnight boundary."""
    now = TimestampNs(day * DAY)
    long = direction is SignalDirection.LONG
    signal = StrategySignal(
        strategy_id=StrategyId("momentum_28d"),
        strategy_version="1.0.0",
        instrument_id=BTC.instrument_id,
        decision_ts_ns=now,
        signal_direction=direction,
        valid=True,
        signal_value=None,
        source_feature_refs=("b" * 64,),
    )
    decision = StrategyDecision.create(
        strategy_id=signal.strategy_id,
        strategy_version="1.0.0",
        instrument_id=BTC.instrument_id,
        venue_id=BTC.venue_id,
        decision_ts_ns=now,
        eligible_execution_ts_ns=now,
        signal=signal,
        momentum_value=0.1 if long else -0.1,
        exact_sign=1 if long else -1,
        validity_status=FeatureValidityStatus.VALID,
        validity_reason_code=None,
        validity_reason=None,
        decision_reason="fixture",
        feature_result_id="b" * 64,
        dataset_id=DATASET,
        dataset_revision_id=REVISION,
        instrument_metadata_revision=METADATA.revision_id,
        universe_revision="u1",
        parameter_hash="c" * 64,
        configuration_hash="a" * 64,
        causation_event_id=f"event-{day}",
    )
    proposal = (
        MultiInstrumentProposalEngine()
        .propose(
            (UniverseInstrument(BTC, METADATA),),
            (decision,),
            instrument_failures=(),
            strategy_id="momentum_28d",
            strategy_version="1.0.0",
            decision_ts_ns=now,
            snapshot_cutoff_ns=now,
            eligible_execution_ts_ns=now,
            dataset_id=str(DATASET),
            dataset_revision_id=str(REVISION),
            configuration_hash="a" * 64,
            universe_revision="u1",
        )
        .proposal
    )
    assert proposal is not None
    ledger = manager.ledger
    marks = {
        position: ValuationMark(Price(Decimal("100")), now, "close")
        for position in (BTC.instrument_id,)
        if ledger.position(position) is not None
    }
    snapshot = build_snapshot(
        ledger.account,
        ledger.state,
        now,
        marks,
        dataset_revision_references=(dataset_revision_reference(DATASET, REVISION),),
    )
    return RebalancePlanner().plan(
        proposal,
        ledger.account,
        snapshot,
        {BTC.instrument_id: DecisionPrice(Price(Decimal("100")), now, REVISION, "close")},
        Registry(),
        {BTC.instrument_id: BTC},
        RunId("run"),
        ExecutionConfig(),
    )


def execute(manager: OrderManager, plan):
    opens = {
        BTC.instrument_id: ExecutionPrice(
            Price(Decimal("100")),
            plan.eligible_execution_ts_ns,
            REVISION,
            f"open-{plan.eligible_execution_ts_ns.value}",
        )
    }
    batch, _ = build_execution_batch(plan, manager.ledger.available_cash, opens, ExecutionConfig())
    manager.schedule_batch(batch)


def test_midnight_decisions_buy_then_sell_at_the_same_boundary() -> None:
    manager = make_manager()

    buy = plan_at(manager, 1, SignalDirection.LONG)
    execute(manager, buy)
    assert manager.get_order(buy.buy_intents[0].order_id).state is OrderState.FILLED
    assert manager.ledger.position(BTC.instrument_id).quantity > 0

    sell = plan_at(manager, 2, SignalDirection.FLAT)
    execute(manager, sell)
    assert manager.get_order(sell.sell_intents[0].order_id).state is OrderState.FILLED
    position = manager.ledger.position(BTC.instrument_id)
    assert position is None or position.quantity == 0
    assert all(fill.fill.execution_ts_ns.value % DAY == 0 for fill in manager.fills)


def test_execution_before_the_decision_is_still_rejected() -> None:
    plan = plan_at(make_manager(), 2, SignalDirection.LONG)
    earlier = TimestampNs(2 * DAY - 1)
    with pytest.raises(ValueError, match="cannot precede"):
        replace(plan.buy_intents[0], eligible_execution_timestamp_ns=earlier)
    with pytest.raises(ValueError, match="cannot precede"):
        replace(plan, eligible_execution_ts_ns=earlier)


def test_order_created_after_its_boundary_is_still_expired() -> None:
    manager = make_manager()
    intent = plan_at(manager, 1, SignalDirection.LONG).buy_intents[0]
    record = manager.submit(intent, TimestampNs(DAY + 1))
    assert record.rejection_code is OrderRejectionCode.EXPIRED_ORDER


def test_earlier_decision_cannot_create_its_order_at_the_open() -> None:
    manager = make_manager()
    intent = plan_at(manager, 2, SignalDirection.LONG).buy_intents[0]
    intent = replace(intent, decision_ts_ns=TimestampNs(2 * DAY - 1))
    record = manager.submit(intent, TimestampNs(2 * DAY))
    assert record.rejection_code is OrderRejectionCode.EXPIRED_ORDER
