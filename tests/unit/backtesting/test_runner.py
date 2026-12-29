from decimal import Decimal

import pytest

from momentum_research_lab.backtesting import (
    BacktestDay,
    BacktestRunner,
    PerformanceMetricConfig,
)
from momentum_research_lab.domain.enums import (
    EventType,
    ExecutionModel,
    InstrumentStatus,
    SignalDirection,
)
from momentum_research_lab.domain.events import EventEnvelope
from momentum_research_lab.domain.experiments import ExperimentManifest
from momentum_research_lab.domain.identifiers import (
    DatasetId,
    DatasetRevisionId,
    EventId,
    ExperimentId,
    InstrumentId,
    RunId,
    SourceId,
    StrategyId,
    VenueId,
)
from momentum_research_lab.domain.instruments import (
    InstrumentConstraints,
    InstrumentIdentity,
    InstrumentMetadataRecord,
)
from momentum_research_lab.domain.primitives import Currency, Money, Price, Quantity, TimestampNs
from momentum_research_lab.domain.signals import StrategySignal
from momentum_research_lab.engine.events.dispatcher import EventBus
from momentum_research_lab.engine.events.payloads import MarketDataReferencePayload
from momentum_research_lab.engine.events.registry import build_default_event_registry
from momentum_research_lab.engine.scheduler.event_queue import EventQueue
from momentum_research_lab.engine.scheduler.scheduler import EventScheduler
from momentum_research_lab.execution.config import ExecutionConfig
from momentum_research_lab.execution.oms import NextOpenAssumedFullFill, OrderManager
from momentum_research_lab.execution.prices import DecisionPrice, ExecutionPrice
from momentum_research_lab.features.validity import FeatureValidityStatus
from momentum_research_lab.portfolio.account import PortfolioAccount
from momentum_research_lab.portfolio.ledger import PortfolioLedger
from momentum_research_lab.portfolio.valuation import ValuationMark
from momentum_research_lab.strategies.multi_instrument import (
    MultiInstrumentProposalEngine,
    TargetPortfolioProposal,
    UniverseInstrument,
)
from momentum_research_lab.strategies.results import StrategyDecision

DAY = 86_400_000_000_000
DECISION = TimestampNs(DAY)
EXECUTION = TimestampNs(DAY)
CLOSE = TimestampNs(2 * DAY)
DATASET = DatasetId("daily-bars")
REVISION = DatasetRevisionId("revision-a")
STRATEGY = StrategyId("momentum_28d")
VENUE = VenueId("binance_spot")
USDT = Currency("USDT")
CONFIG_HASH = "c" * 64


def identity(symbol: str, base: str) -> InstrumentIdentity:
    return InstrumentIdentity(
        InstrumentId(symbol),
        VENUE,
        f"{base}/USDT",
        Currency(base),
        USDT,
        f"{base}USDT",
    )


def metadata(item: InstrumentIdentity) -> InstrumentMetadataRecord:
    constraints = InstrumentConstraints(
        market_quantity_step=Quantity(Decimal("0.1")),
        market_minimum_quantity=Quantity(Decimal("0.1")),
        minimum_notional=Decimal("10"),
        market_maximum_quantity=Quantity(Decimal("100000")),
    )
    return InstrumentMetadataRecord(
        instrument_id=item.instrument_id,
        valid_from_ns=TimestampNs(0),
        valid_to_ns=None,
        as_of_ingest_ns=DECISION,
        revision_id=f"metadata-{item.instrument_id}",
        status=InstrumentStatus.ACTIVE,
        source_id=SourceId("fixture"),
        constraints=constraints,
        knowledge_ts_ns=DECISION,
        revision_seq=1,
        historical_evidence=True,
        unknown_source_filters=(),
        listing_at_ns=TimestampNs(0),
    )


def strategy_decision(item: InstrumentIdentity) -> StrategyDecision:
    signal = StrategySignal(
        strategy_id=STRATEGY,
        strategy_version="1.0.0",
        instrument_id=item.instrument_id,
        decision_ts_ns=DECISION,
        signal_direction=SignalDirection.LONG,
        valid=True,
        signal_value=None,
        source_feature_refs=("b" * 64,),
    )
    return StrategyDecision.create(
        strategy_id=STRATEGY,
        strategy_version="1.0.0",
        instrument_id=item.instrument_id,
        venue_id=VENUE,
        decision_ts_ns=DECISION,
        eligible_execution_ts_ns=EXECUTION,
        signal=signal,
        momentum_value=Decimal("0.1"),
        exact_sign=1,
        validity_status=FeatureValidityStatus.VALID,
        validity_reason_code=None,
        validity_reason=None,
        decision_reason="fixture",
        feature_result_id="b" * 64,
        dataset_id=DATASET,
        dataset_revision_id=REVISION,
        instrument_metadata_revision=f"metadata-{item.instrument_id}",
        universe_revision="universe-r1",
        parameter_hash="d" * 64,
        configuration_hash=CONFIG_HASH,
        causation_event_id=f"event-{item.instrument_id}",
    )


class MetadataRegistry:
    def __init__(self, records: dict[InstrumentId, InstrumentMetadataRecord]) -> None:
        self.records = records

    def lookup(
        self,
        instrument_id: InstrumentId,
        *,
        valid_at_ns: TimestampNs,
        decision_ts_ns: TimestampNs,
        snapshot_cutoff_ns: TimestampNs,
    ) -> InstrumentMetadataRecord | None:
        del valid_at_ns, decision_ts_ns, snapshot_cutoff_ns
        return self.records.get(instrument_id)


def market_close_event(item: InstrumentIdentity, ordinal: int) -> EventEnvelope:
    payload = MarketDataReferencePayload(
        DATASET,
        REVISION,
        item.instrument_id,
        SourceId("fixture-market-data"),
        f"bar-{item.instrument_id}",
        f"source-revision-{item.instrument_id}",
        EventType.BAR_CLOSE.value,
        TimestampNs(0),
        DECISION,
    )
    return EventEnvelope(
        EventId(f"bar-close-{ordinal}"),
        EventType.BAR_CLOSE,
        SourceId("fixture-market-data"),
        DECISION,
        3,
        payload,
        source_sequence=ordinal,
        source_priority=0,
        source_record_ordinal=ordinal,
        ingest_sequence=None,
        available_at_ns=DECISION,
        barrier_ts_ns=DECISION,
        producer_category="market-data",
    )


def fixture() -> tuple[
    ExperimentManifest, BacktestDay, PortfolioAccount, PortfolioLedger, OrderManager
]:
    btc = identity("BTCUSDT", "BTC")
    eth = identity("ETHUSDT", "ETH")
    items = (btc, eth)
    records = tuple(metadata(item) for item in items)
    outcome = MultiInstrumentProposalEngine().propose(
        tuple(
            UniverseInstrument(item, record)
            for item, record in zip(items, records, strict=True)
        ),
        tuple(strategy_decision(item) for item in items),
        instrument_failures=(),
        strategy_id=str(STRATEGY),
        strategy_version="1.0.0",
        decision_ts_ns=DECISION,
        snapshot_cutoff_ns=DECISION,
        eligible_execution_ts_ns=EXECUTION,
        dataset_id=str(DATASET),
        dataset_revision_id=str(REVISION),
        configuration_hash=CONFIG_HASH,
        universe_revision="universe-r1",
    )
    assert outcome.proposal is not None
    proposal: TargetPortfolioProposal = outcome.proposal
    account = PortfolioAccount(
        "backtest-account",
        USDT,
        Money(Decimal("10000"), USDT),
        TimestampNs(1),
        "a" * 64,
    )
    ledger = PortfolioLedger(account)
    registry = MetadataRegistry(
        {
            item.instrument_id: record
            for item, record in zip(items, records, strict=True)
        }
    )
    execution_config = ExecutionConfig()
    day = BacktestDay(
        proposal,
        tuple(market_close_event(item, index) for index, item in enumerate(items)),
        tuple(
            (
                item.instrument_id,
                DecisionPrice(
                    Price(price), DECISION, REVISION, f"close-{item.instrument_id}"
                ),
            )
            for item, price in ((btc, Decimal("100")), (eth, Decimal("50")))
        ),
        tuple(
            (
                item.instrument_id,
                ExecutionPrice(
                    Price(price), EXECUTION, REVISION, f"open-{item.instrument_id}"
                ),
            )
            for item, price in ((btc, Decimal("101")), (eth, Decimal("51")))
        ),
        (),
        tuple(
            (
                item.instrument_id,
                ValuationMark(Price(price), CLOSE, f"close-mark-{item.instrument_id}"),
            )
            for item, price in ((btc, Decimal("105")), (eth, Decimal("55")))
        ),
        tuple((item.instrument_id, item) for item in items),
        registry,
        RunId("run-1"),
        execution_config,
        CLOSE,
    )
    manifest = ExperimentManifest(
        ExperimentId("experiment-1"),
        RunId("run-1"),
        STRATEGY,
        "1.0.0",
        DATASET,
        REVISION,
        tuple(item.instrument_id for item in items),
        DECISION,
        CLOSE,
        ExecutionModel.NEXT_BAR_OPEN,
        CONFIG_HASH,
        "code-revision",
        TimestampNs(1),
    )
    event_registry = build_default_event_registry()
    scheduler = EventScheduler(EventBus(event_registry), EventQueue(event_registry))
    manager = OrderManager(
        ledger,
        scheduler,
        lambda instrument_id: {item.instrument_id: item for item in items}[instrument_id],
        fill_model=NextOpenAssumedFullFill(),
    )
    return manifest, day, account, ledger, manager


def test_backtest_runner_executes_stage5_to_stage6_at_same_timestamp_next_open() -> None:
    manifest, day, account, ledger, manager = fixture()
    result = BacktestRunner(account, ledger, manager).run(
        manifest,
        (day,),
        PerformanceMetricConfig(365, Decimal(0)),
    )
    assert len(result.day_results) == 1
    assert len(result.fills) == 2
    assert len(result.orders) == 2
    assert len(result.account_snapshots) == 2
    assert result.equity_curve[0].nav == Decimal("10000")
    assert result.equity_curve[1].nav > result.equity_curve[0].nav
    assert result.metrics.open_trade_count == 2
    assert result.metrics.closed_trade_count == 0
    assert len(result.result_digest) == 64
    assert result.day_results[0].execution_result.reconciliation.reconciled


def test_backtest_day_rejects_future_decision_evidence() -> None:
    manifest, day, account, ledger, manager = fixture()
    event = day.decision_events[0]
    invalid = EventEnvelope(
        EventId("future-event"),
        EventType.BAR_CLOSE,
        event.source_id,
        TimestampNs(DECISION.value + 1),
        3,
        event.payload,
        source_priority=0,
        ingest_sequence=None,
        available_at_ns=TimestampNs(DECISION.value + 1),
        barrier_ts_ns=TimestampNs(DECISION.value + 1),
        producer_category="market-data",
    )
    with pytest.raises(ValueError, match="decision boundary"):
        BacktestDay(
            day.proposal,
            (invalid,),
            day.decision_prices,
            day.execution_prices,
            day.decision_marks,
            day.close_marks,
            day.identities,
            day.metadata_lookup,
            day.run_id,
            day.execution_config,
            day.close_timestamp_ns,
        )


def test_backtest_runner_rejects_empty_days_and_nonfresh_account() -> None:
    manifest, day, account, ledger, manager = fixture()
    runner = BacktestRunner(account, ledger, manager)
    with pytest.raises(ValueError, match="at least one daily observation"):
        runner.run(manifest, (), PerformanceMetricConfig(365, Decimal(0)))
    ledger.reserve_cash(
        Decimal("1"),
        TimestampNs(2),
        source_reference="fixture",
        idempotency_key="reserve-1",
    )
    with pytest.raises(ValueError, match="fresh, empty"):
        runner._validate_initial_state(manifest, (day,))


def test_backtest_runner_is_single_use() -> None:
    manifest, day, account, ledger, manager = fixture()
    runner = BacktestRunner(account, ledger, manager)
    runner.run(manifest, (day,), PerformanceMetricConfig(365, Decimal(0)))
    with pytest.raises(RuntimeError, match="single-use"):
        runner.run(manifest, (day,), PerformanceMetricConfig(365, Decimal(0)))
