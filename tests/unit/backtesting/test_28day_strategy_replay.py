from decimal import Decimal

from momentum_research_lab.backtesting import BacktestDay, BacktestRunner, PerformanceMetricConfig
from momentum_research_lab.domain.enums import (
    EventType,
    ExecutionModel,
    InstrumentStatus,
    MarketDataInterval,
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
from momentum_research_lab.engine.events.dispatcher import EventBus
from momentum_research_lab.engine.events.payloads import MarketDataReferencePayload
from momentum_research_lab.engine.events.registry import build_default_event_registry
from momentum_research_lab.engine.scheduler.event_queue import EventQueue
from momentum_research_lab.engine.scheduler.scheduler import EventScheduler
from momentum_research_lab.execution.config import ExecutionConfig
from momentum_research_lab.execution.oms import NextOpenAssumedFullFill, OrderManager
from momentum_research_lab.execution.prices import DecisionPrice, ExecutionPrice
from momentum_research_lab.features.metadata import FeatureValueType
from momentum_research_lab.features.results import FeatureResult
from momentum_research_lab.features.validity import FeatureValidity, FeatureValidityStatus
from momentum_research_lab.portfolio.account import PortfolioAccount
from momentum_research_lab.portfolio.ledger import PortfolioLedger
from momentum_research_lab.portfolio.valuation import ValuationMark
from momentum_research_lab.strategies.context import StrategyContext
from momentum_research_lab.strategies.momentum_28d.strategy import (
    MOMENTUM_FEATURE_ID,
    MOMENTUM_FEATURE_VERSION,
    Momentum28Strategy,
)
from momentum_research_lab.strategies.multi_instrument import (
    MultiInstrumentProposalEngine,
    UniverseInstrument,
)

DAY = 86_400_000_000_000
DATASET = DatasetId("daily-bars")
REVISION = DatasetRevisionId("revision-a")
STRATEGY = StrategyId("momentum_28d")
VENUE = VenueId("binance_spot")
USDT = Currency("USDT")
PARAMETERS = (
    ("lookback_period", 28),
    ("long_threshold", Decimal("0")),
    ("decision_interval", "1d"),
    ("missing_data_policy", "REQUIRE_CONTIGUOUS_DAILY_OBSERVATIONS"),
)
PARAMETER_HASH = "b" * 64
CONFIG_HASH = "c" * 64


class MetadataRegistry:
    def __init__(self, records: tuple[InstrumentMetadataRecord, ...]) -> None:
        self.records = {record.instrument_id: record for record in records}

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


def make_feature(
    observation_ns: int,
    decision_ns: int,
    sign: int,
    value: float,
    instrument_id: str = "BTCUSDT",
) -> FeatureResult:
    return FeatureResult.create(
        feature_id=MOMENTUM_FEATURE_ID,
        feature_version=MOMENTUM_FEATURE_VERSION,
        instrument_id=InstrumentId(instrument_id),
        venue_id=VENUE,
        interval=MarketDataInterval.ONE_DAY,
        observation_ts_ns=TimestampNs(observation_ns),
        available_at_ns=TimestampNs(decision_ns),
        computed_at_ns=TimestampNs(decision_ns),
        value=value,
        value_type=FeatureValueType.NUMERIC,
        unit="decimal_return",
        validity=FeatureValidity(FeatureValidityStatus.VALID),
        parameter_hash=PARAMETER_HASH,
        configuration_hash=CONFIG_HASH,
        numerical_policy_version="numeric-v1",
        implementation_version="1.0.0",
        dataset_id=DATASET,
        dataset_revision_id=REVISION,
        lineage_digest="d" * 64,
        input_count=29,
        warmup_required=29,
        warmup_observed=29,
        exact_sign=sign,
    )


def make_proposal(
    feature: FeatureResult,
    decision_ns: int,
    eligible_ns: int,
    *,
    other_feature: FeatureResult | None = None,
):
    constraints = InstrumentConstraints(
        market_quantity_step=Quantity(Decimal("0.001")),
        market_minimum_quantity=Quantity(Decimal("0.001")),
        minimum_notional=Decimal("10"),
        market_maximum_quantity=Quantity(Decimal("100000")),
    )
    items = (
        InstrumentIdentity(
            InstrumentId("BTCUSDT"), VENUE, "BTC/USDT", Currency("BTC"), USDT, "BTCUSDT"
        ),
    )
    features = (feature,)
    if other_feature is not None:
        items += (
            InstrumentIdentity(
                InstrumentId("ETHUSDT"), VENUE, "ETH/USDT", Currency("ETH"), USDT, "ETHUSDT"
            ),
        )
        features += (other_feature,)

    decisions = tuple(
        Momentum28Strategy().evaluate(
            StrategyContext(
                strategy_id=STRATEGY,
                strategy_version="1.0.0",
                instrument_id=item.instrument_id,
                venue_id=VENUE,
                interval=MarketDataInterval.ONE_DAY,
                quote_currency=USDT,
                instrument_type="SPOT",
                decision_ts_ns=TimestampNs(decision_ns),
                eligible_execution_ts_ns=TimestampNs(eligible_ns),
                feature_results=(item_feature,),
                dataset_id=DATASET,
                dataset_revision_id=REVISION,
                instrument_metadata_revision="metadata-r1",
                universe_revision="universe-r1",
                configuration_hash=CONFIG_HASH,
                run_id=RunId("run-28d"),
                causation_event_id=f"close-{decision_ns}-{item.instrument_id}",
            ),
            PARAMETERS,
            PARAMETER_HASH,
        )
        for item, item_feature in zip(items, features, strict=True)
    )
    records = tuple(
        InstrumentMetadataRecord(
            instrument_id=item.instrument_id,
            valid_from_ns=TimestampNs(0),
            valid_to_ns=None,
            as_of_ingest_ns=TimestampNs(decision_ns),
            revision_id="metadata-r1",
            status=InstrumentStatus.ACTIVE,
            source_id=SourceId("fixture"),
            constraints=constraints,
            knowledge_ts_ns=TimestampNs(decision_ns),
            revision_seq=1,
            historical_evidence=True,
            listing_at_ns=TimestampNs(0),
        )
        for item in items
    )
    outcome = MultiInstrumentProposalEngine().propose(
        tuple(
            UniverseInstrument(item, record)
            for item, record in zip(items, records, strict=True)
        ),
        decisions,
        instrument_failures=(),
        strategy_id=str(STRATEGY),
        strategy_version="1.0.0",
        decision_ts_ns=TimestampNs(decision_ns),
        snapshot_cutoff_ns=TimestampNs(decision_ns),
        eligible_execution_ts_ns=TimestampNs(eligible_ns),
        dataset_id=str(DATASET),
        dataset_revision_id=str(REVISION),
        configuration_hash=CONFIG_HASH,
        universe_revision="universe-r1",
    )
    assert outcome.proposal is not None
    return items, records, outcome.proposal


def close_event(
    decision_ns: int, valid_to_ns: int, event_number: int, instrument_id: str = "BTCUSDT"
) -> EventEnvelope:
    payload = MarketDataReferencePayload(
        DATASET,
        REVISION,
        InstrumentId(instrument_id),
        SourceId("fixture-market-data"),
        f"daily-close-{event_number}",
        f"source-revision-{event_number}",
        EventType.BAR_CLOSE.value,
        TimestampNs(valid_to_ns - DAY),
        TimestampNs(valid_to_ns),
    )
    return EventEnvelope(
        EventId(f"28d-bar-close-{event_number}"),
        EventType.BAR_CLOSE,
        SourceId("fixture-market-data"),
        TimestampNs(decision_ns),
        3,
        payload,
        source_sequence=event_number,
        source_priority=0,
        source_record_ordinal=event_number,
        ingest_sequence=None,
        available_at_ns=TimestampNs(decision_ns),
        barrier_ts_ns=TimestampNs(decision_ns),
        producer_category="market-data",
    )


def test_original_momentum_28d_long_flat_strategy_replays_as_one_closed_trade() -> None:
    decision_1 = 29 * DAY + 5
    execution_1 = 30 * DAY
    close_1 = 30 * DAY + 5
    decision_2 = close_1
    execution_2 = 31 * DAY
    close_2 = 31 * DAY + 5

    feature_long = make_feature(29 * DAY, decision_1, 1, 0.1)
    btc_flat = make_feature(30 * DAY, decision_2, 0, 0.0)
    eth_long = make_feature(30 * DAY, decision_2, 1, 0.1, "ETHUSDT")
    items_1, metadata_1, proposal_long = make_proposal(
        feature_long, decision_1, execution_1
    )
    items_2, metadata_2, proposal_rotate = make_proposal(
        btc_flat, decision_2, execution_2, other_feature=eth_long
    )
    btc, = items_1
    btc_2, eth = items_2
    registry_1 = MetadataRegistry(metadata_1)
    registry_2 = MetadataRegistry(metadata_2)

    config = ExecutionConfig()
    day_long = BacktestDay(
        proposal_long,
        (close_event(decision_1, 29 * DAY, 1),),
        (
            (
                btc.instrument_id,
                DecisionPrice(Price(100), TimestampNs(decision_1), REVISION, "close-29"),
            ),
        ),
        (
            (
                btc.instrument_id,
                ExecutionPrice(Price(101), TimestampNs(execution_1), REVISION, "open-30"),
            ),
        ),
        (),
        (
            (btc.instrument_id, ValuationMark(Price(105), TimestampNs(close_1), "close-30")),
        ),
        ((btc.instrument_id, btc),),
        registry_1,
        RunId("run-28d"),
        config,
        TimestampNs(close_1),
    )
    day_rotate = BacktestDay(
        proposal_rotate,
        (
            close_event(decision_2, 30 * DAY, 2, "BTCUSDT"),
            close_event(decision_2, 30 * DAY, 3, "ETHUSDT"),
        ),
        (
            (
                btc_2.instrument_id,
                DecisionPrice(Price(105), TimestampNs(decision_2), REVISION, "close-30-btc"),
            ),
            (
                eth.instrument_id,
                DecisionPrice(Price(50), TimestampNs(decision_2), REVISION, "close-30-eth"),
            ),
        ),
        (
            (
                btc_2.instrument_id,
                ExecutionPrice(Price(110), TimestampNs(execution_2), REVISION, "open-31-btc"),
            ),
            (
                eth.instrument_id,
                ExecutionPrice(Price(51), TimestampNs(execution_2), REVISION, "open-31-eth"),
            ),
        ),
        (
            (
                btc_2.instrument_id,
                ValuationMark(Price(105), TimestampNs(decision_2), "close-30-btc"),
            ),
            (
                eth.instrument_id,
                ValuationMark(Price(50), TimestampNs(decision_2), "close-30-eth"),
            ),
        ),
        (
            (btc_2.instrument_id, ValuationMark(Price(110), TimestampNs(close_2), "close-31-btc")),
            (eth.instrument_id, ValuationMark(Price(55), TimestampNs(close_2), "close-31-eth")),
        ),
        ((btc_2.instrument_id, btc_2), (eth.instrument_id, eth)),
        registry_2,
        RunId("run-28d"),
        config,
        TimestampNs(close_2),
    )

    account = PortfolioAccount(
        "momentum-28d-account",
        USDT,
        Money(Decimal("10000"), USDT),
        TimestampNs(1),
        "a" * 64,
    )
    ledger = PortfolioLedger(account)
    event_registry = build_default_event_registry()
    scheduler = EventScheduler(EventBus(event_registry), EventQueue(event_registry))
    order_manager = OrderManager(
        ledger,
        scheduler,
        lambda instrument_id: next(
            (item for item in items_2 if item.instrument_id == instrument_id), None
        ),
        fill_model=NextOpenAssumedFullFill(),
    )
    manifest = ExperimentManifest(
        ExperimentId("momentum-28d-backtest"),
        RunId("run-28d"),
        STRATEGY,
        "1.0.0",
        DATASET,
        REVISION,
        (btc.instrument_id, eth.instrument_id),
        TimestampNs(decision_1),
        TimestampNs(close_2),
        ExecutionModel.NEXT_BAR_OPEN,
        CONFIG_HASH,
        "code-revision",
        TimestampNs(1),
    )

    result = BacktestRunner(account, ledger, order_manager).run(
        manifest,
        (day_long, day_rotate),
        PerformanceMetricConfig(365, Decimal(0)),
    )

    assert proposal_long.weights[0][1].value == Decimal(1)
    assert dict((str(key), weight.value) for key, weight in proposal_rotate.weights) == {
        "BTCUSDT": Decimal(0),
        "ETHUSDT": Decimal(1),
    }
    assert result.metrics.closed_trade_count == 1
    assert result.metrics.open_trade_count == 1
    assert result.metrics.winning_trade_count == 1
    assert result.metrics.gross_profit > 0
    assert result.trades[0].instrument_id == "BTCUSDT"
    assert result.trades[0].status.value == "CLOSED"
    assert result.trades[1].instrument_id == "ETHUSDT"
    assert result.trades[1].status.value == "OPEN"
    assert len(result.fills) == 3
    assert result.day_results[0].execution_result.reconciliation.reconciled
    assert result.day_results[1].execution_result.reconciliation.reconciled
