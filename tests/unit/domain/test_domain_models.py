from dataclasses import FrozenInstanceError, replace
from datetime import UTC, datetime
from decimal import Decimal

import pytest
from hypothesis import given
from hypothesis import strategies as st

from momentum_research_lab.domain.enums import (
    AvailabilityBasis,
    EventPhase,
    EventType,
    TimestampBasis,
    ExecutionModel,
    InstrumentStatus,
    MarketDataInterval,
    OrderSide,
    OrderStatus,
    OrderType,
    SignalDirection,
)
from momentum_research_lab.domain.events import EventEnvelope, EventTimestampBasis
from momentum_research_lab.domain.experiments import ExperimentManifest
from momentum_research_lab.domain.identifiers import (
    DatasetId,
    DatasetRevisionId,
    EventId,
    DatasetId,
    DatasetRevisionId,
    ExperimentId,
    FillId,
    InstrumentId,
    OrderId,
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
from momentum_research_lab.domain.market_data import DailyBar
from momentum_research_lab.engine.events.identifiers import (
    canonical_event_id,
    decision_cycle_id,
    market_data_idempotency_key,
)
from momentum_research_lab.engine.events.payloads import MarketDataReferencePayload
from momentum_research_lab.domain.orders import ExecutionReport, Fill, OrderIntent
from momentum_research_lab.domain.portfolio import (
    CashBalance,
    PortfolioSnapshot,
    Position,
)
from momentum_research_lab.domain.primitives import (
    BasisPoints,
    Currency,
    Money,
    PortfolioWeight,
    Price,
    Quantity,
    TimestampNs,
    datetime_to_timestamp_ns,
)
from momentum_research_lab.domain.serialization import (
    canonical_json_text,
    versioned_domain_record,
)
from momentum_research_lab.domain.signals import (
    StrategySignal,
    TargetPortfolio,
    TargetWeight,
)

USD = Currency("USD")
USDT = Currency("USDT")
IID = InstrumentId("BINANCE:BTCUSDT")
VENUE = VenueId("BINANCE")
STRATEGY = StrategyId("momentum-28")
SOURCE = SourceId("historical-bars")


def test_identifier_validation_and_identity() -> None:
    assert InstrumentId(" BTC-USD ") == "BTC-USD"
    with pytest.raises(ValueError):
        InstrumentId("../btc")
    assert type(InstrumentId("BTC")) is InstrumentId
    assert type(VenueId("BTC")) is VenueId


def test_exact_primitives_and_currency_arithmetic() -> None:
    assert BasisPoints(Decimal("12.5")).as_rate() == Decimal("0.00125")
    assert Money(Decimal("10"), USD) + Money(Decimal("2"), USD) == Money(Decimal("12"), USD)
    with pytest.raises(ValueError):
        _ = Money(Decimal("1"), USD) + Money(Decimal("1"), USDT)
    with pytest.raises(TypeError):
        Price(1.25)  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        Price(Decimal("0"))
    with pytest.raises(ValueError):
        PortfolioWeight(Decimal("1.01"))


def test_timestamp_conversion_rejects_naive_datetime() -> None:
    with pytest.raises(ValueError):
        datetime_to_timestamp_ns(datetime(2025, 1, 1))
    assert datetime_to_timestamp_ns(datetime(1970, 1, 1, tzinfo=UTC)) == TimestampNs(0)


@given(st.integers(min_value=0, max_value=10**18))
def test_timestamp_primitive_preserves_integer(ns: int) -> None:
    assert int(TimestampNs(ns)) == ns


def test_instrument_metadata_and_constraints() -> None:
    constraints = InstrumentConstraints(
        Price(Decimal("0.01")),
        Quantity(Decimal("0.001")),
        Quantity(Decimal("0.001")),
        Decimal("5"),
    )
    identity = InstrumentIdentity(IID, VENUE, "BTC/USDT", Currency("BTC"), USDT, "BTCUSDT")
    record = InstrumentMetadataRecord(
        IID,
        TimestampNs(10),
        TimestampNs(20),
        TimestampNs(30),
        "rev-1",
        InstrumentStatus.ACTIVE,
        SOURCE,
        constraints,
    )
    assert identity.venue_symbol == "BTCUSDT" and record.valid_to_ns == TimestampNs(20)
    with pytest.raises(ValueError):
        InstrumentMetadataRecord(
            IID,
            TimestampNs(20),
            TimestampNs(20),
            TimestampNs(30),
            "rev-1",
            InstrumentStatus.ACTIVE,
            SOURCE,
            constraints,
        )


def test_daily_bar_ohlc_and_availability_contract() -> None:
    bar = DailyBar(
        IID,
        VENUE,
        MarketDataInterval.ONE_DAY,
        TimestampNs(0),
        TimestampNs(86_400_000_000_000),
        TimestampNs(86_400_000_000_000),
        Price(Decimal("10")),
        Price(Decimal("12")),
        Price(Decimal("9")),
        Price(Decimal("11")),
        Quantity(Decimal("100")),
        SOURCE,
        "r1",
    )
    assert bar.close.amount == Decimal("11")
    with pytest.raises(ValueError):
        DailyBar(
            IID,
            VENUE,
            MarketDataInterval.ONE_DAY,
            TimestampNs(0),
            TimestampNs(10),
            TimestampNs(9),
            Price(Decimal("10")),
            Price(Decimal("12")),
            Price(Decimal("9")),
            Price(Decimal("11")),
            Quantity(Decimal("1")),
            SOURCE,
            "r1",
        )
    with pytest.raises(ValueError):
        DailyBar(
            IID,
            VENUE,
            MarketDataInterval.ONE_DAY,
            TimestampNs(0),
            TimestampNs(10),
            TimestampNs(10),
            Price(Decimal("10")),
            Price(Decimal("8")),
            Price(Decimal("9")),
            Price(Decimal("11")),
            Quantity(Decimal("1")),
            SOURCE,
            "r1",
        )


def test_signal_target_uniqueness_and_immutability() -> None:
    ts = TimestampNs(100)
    signal = StrategySignal(STRATEGY, "1.0", IID, ts, SignalDirection.LONG, True, Decimal("0.2"))
    target = TargetWeight(IID, PortfolioWeight(Decimal("1")), ts, STRATEGY)
    portfolio = TargetPortfolio((target,), ts, "1.0", USDT, "paper-account")
    assert signal.valid and portfolio.valid
    with pytest.raises(FrozenInstanceError):
        signal.valid = False  # type: ignore[misc]
    with pytest.raises(ValueError):
        TargetPortfolio((target, target), ts, "1.0", USDT, "paper-account")


def test_portfolio_snapshot_structure() -> None:
    cash = CashBalance(USDT, Money(Decimal("100"), USDT), Money(Decimal("0"), USDT))
    pos = Position(
        IID,
        Decimal("1"),
        Price(Decimal("10")),
        Money(Decimal("10"), USDT),
        Money(Decimal("0"), USDT),
        Money(Decimal("0"), USDT),
    )
    snap = PortfolioSnapshot(
        "p1",
        TimestampNs(10),
        (cash,),
        (pos,),
        Money(Decimal("110"), USDT),
        Decimal("0.1"),
        Decimal("0.1"),
        USDT,
    )
    assert snap.net_asset_value.amount == Decimal("110")


def test_order_fill_and_execution_report_invariants() -> None:
    intent = OrderIntent(
        OrderId("o1"),
        IID,
        OrderSide.BUY,
        OrderType.LIMIT,
        Quantity(Decimal("2")),
        TimestampNs(10),
        STRATEGY,
        RunId("run1"),
        Price(Decimal("10")),
    )
    report = ExecutionReport(
        intent.order_id,
        OrderStatus.PARTIALLY_FILLED,
        Quantity(Decimal("2")),
        Quantity(Decimal("1")),
        Quantity(Decimal("1")),
        TimestampNs(10),
        TimestampNs(11),
    )
    fill = Fill(
        FillId("f1"),
        intent.order_id,
        IID,
        OrderSide.BUY,
        Quantity(Decimal("1")),
        Price(Decimal("10")),
        Decimal("0.01"),
        USDT,
        TimestampNs(11),
    )
    assert report.filled_quantity.amount == fill.fill_quantity.amount
    with pytest.raises(ValueError):
        ExecutionReport(
            intent.order_id,
            OrderStatus.FILLED,
            Quantity(Decimal("2")),
            Quantity(Decimal("1")),
            Quantity(Decimal("0")),
            TimestampNs(10),
            TimestampNs(11),
        )
    with pytest.raises(ValueError):
        Fill(
            FillId("f2"),
            intent.order_id,
            IID,
            OrderSide.BUY,
            Quantity(Decimal("1")),
            Price(Decimal("10")),
            Decimal("-1"),
            USDT,
            TimestampNs(11),
        )


def test_experiment_manifest_and_event_envelope() -> None:
    manifest = ExperimentManifest(
        ExperimentId("exp1"),
        RunId("run1"),
        STRATEGY,
        "1.0",
        DatasetId("dataset1"),
        DatasetRevisionId("rev1"),
        (IID,),
        TimestampNs(1),
        TimestampNs(2),
        ExecutionModel.NEXT_BAR_OPEN,
        "a" * 64,
        "deadbeef",
        TimestampNs(3),
    )
    run_id = RunId("run1")
    barrier = TimestampNs(3)
    source_rank = 0
    source_priority = EventPhase.BAR_CLOSE.value * 1000 + source_rank
    source_sequence = -1
    ingest_sequence = 1
    event_id = canonical_event_id(
        run_id=run_id,
        barrier_ts_ns=barrier,
        source_priority=source_priority,
        source_sequence=source_sequence,
        ingest_sequence=ingest_sequence,
        event_type=EventType.BAR_AVAILABLE,
        instrument_id=IID,
    )
    reference = MarketDataReferencePayload(
        dataset_id=DatasetId("dataset1"),
        dataset_revision_id=DatasetRevisionId("rev1"),
        instrument_id=IID,
        source_id=SOURCE,
        source_record_id="row-1",
        source_revision_id="source-rev-1",
        interval="1d",
        event_kind="BAR_AVAILABLE",
        valid_from_ns=TimestampNs(1),
    )
    event = EventEnvelope(
        event_id=event_id,
        event_type=EventType.BAR_AVAILABLE,
        run_id=run_id,
        phase=EventPhase.BAR_CLOSE,
        source_id=SOURCE,
        producer_category="market-data",
        source_rank=source_rank,
        source_priority=source_priority,
        ingest_sequence=ingest_sequence,
        ingest_ts_ns=TimestampNs(3),
        barrier_ts_ns=barrier,
        schema_version=1,
        payload=reference,
        idempotency_key=market_data_idempotency_key(
            source_id=SOURCE,
            instrument_id=IID,
            interval="1d",
            source_record_id="row-1",
            source_revision_id="source-rev-1",
        ),
        correlation_id=decision_cycle_id(run_id, barrier),
        ts_basis=EventTimestampBasis(
            exchange=TimestampBasis.SOURCE,
            receive=TimestampBasis.SYSTEM,
            ingest=TimestampBasis.SYSTEM,
            availability=TimestampBasis.SOURCE,
            barrier=TimestampBasis.SIMULATED,
        ),
        source_sequence=source_sequence,
        source_record_ordinal=0,
        instrument_id=IID,
        exchange_ts_ns=TimestampNs(1),
        recv_ts_ns=TimestampNs(2),
        available_at_ns=TimestampNs(3),
    )
    assert manifest.execution_model is ExecutionModel.NEXT_BAR_OPEN
    assert event.ingest_ts_ns.value == 3
    with pytest.raises(ValueError):
        replace(event, ingest_ts_ns=TimestampNs(1))


def test_versioned_canonical_serialization_is_stable() -> None:
    signal = StrategySignal(
        STRATEGY,
        "1.0",
        IID,
        TimestampNs(123),
        SignalDirection.LONG,
        True,
        Decimal("1.2300"),
    )
    first = canonical_json_text(signal)
    assert first == canonical_json_text(signal) and '"signal_value":"1.23"' in first
    assert versioned_domain_record(signal)["schema_version"] == 1


def test_daily_bar_exposes_stage_1_as_of_alias_and_physical_ingestion() -> None:
    bar_end = TimestampNs(86_400_000_000_000)
    physical = TimestampNs(bar_end.value + 10_000_000)
    bar = DailyBar(
        IID,
        VENUE,
        MarketDataInterval.ONE_DAY,
        TimestampNs(0),
        bar_end,
        physical,
        Price(Decimal("10")),
        Price(Decimal("12")),
        Price(Decimal("9")),
        Price(Decimal("11")),
        Quantity(Decimal("100")),
        SOURCE,
        "r1",
        physical_ingested_at_ns=physical,
        availability_basis=AvailabilityBasis.UNKNOWN,
        source_file_hash="a" * 64,
        source_file="raw/btc.csv",
    )
    assert bar.as_of_ingest_ns == physical
    assert bar.physical_ingested_at_ns == physical


def test_daily_bar_source_availability_requires_authoritative_timestamp() -> None:
    bar_end = TimestampNs(86_400_000_000_000)
    published = TimestampNs(bar_end.value + 1_000)
    bar = DailyBar(
        IID,
        VENUE,
        MarketDataInterval.ONE_DAY,
        TimestampNs(0),
        bar_end,
        published,
        Price(Decimal("10")),
        Price(Decimal("12")),
        Price(Decimal("9")),
        Price(Decimal("11")),
        Quantity(Decimal("100")),
        SOURCE,
        "r1",
        physical_ingested_at_ns=TimestampNs(published.value + 1_000),
        source_published_at_ns=published,
        availability_basis=AvailabilityBasis.SOURCE,
    )
    assert bar.availability_basis is AvailabilityBasis.SOURCE
    with pytest.raises(ValueError, match="requires source_published_at_ns"):
        DailyBar(
            IID,
            VENUE,
            MarketDataInterval.ONE_DAY,
            TimestampNs(0),
            bar_end,
            published,
            Price(Decimal("10")),
            Price(Decimal("12")),
            Price(Decimal("9")),
            Price(Decimal("11")),
            Quantity(Decimal("100")),
            SOURCE,
            "r1",
            availability_basis=AvailabilityBasis.SOURCE,
        )


def test_daily_bar_modeled_availability_requires_model_identity_and_parameters() -> None:
    bar_end = TimestampNs(86_400_000_000_000)
    modeled = TimestampNs(bar_end.value + 5_000_000)
    bar = DailyBar(
        IID,
        VENUE,
        MarketDataInterval.ONE_DAY,
        TimestampNs(0),
        bar_end,
        modeled,
        Price(Decimal("10")),
        Price(Decimal("12")),
        Price(Decimal("9")),
        Price(Decimal("11")),
        Quantity(Decimal("100")),
        SOURCE,
        "r1",
        availability_basis=AvailabilityBasis.MODELED,
        availability_model_id="bar-close-plus-5ms",
        availability_model_parameters=(("delay_ns", "5000000"),),
    )
    assert bar.availability_basis is AvailabilityBasis.MODELED
    with pytest.raises(ValueError, match="requires availability_model_id"):
        DailyBar(
            IID,
            VENUE,
            MarketDataInterval.ONE_DAY,
            TimestampNs(0),
            bar_end,
            modeled,
            Price(Decimal("10")),
            Price(Decimal("12")),
            Price(Decimal("9")),
            Price(Decimal("11")),
            Quantity(Decimal("100")),
            SOURCE,
            "r1",
            availability_basis=AvailabilityBasis.MODELED,
        )


def test_daily_bar_rejects_invalid_provenance_and_taker_volume() -> None:
    with pytest.raises(ValueError, match="lowercase SHA-256"):
        DailyBar(
            IID,
            VENUE,
            MarketDataInterval.ONE_DAY,
            TimestampNs(0),
            TimestampNs(86_400_000_000_000),
            TimestampNs(86_400_000_000_000),
            Price(Decimal("10")),
            Price(Decimal("12")),
            Price(Decimal("9")),
            Price(Decimal("11")),
            Quantity(Decimal("100")),
            SOURCE,
            "r1",
            source_file_hash="not-a-hash",
        )
    with pytest.raises(ValueError, match="taker-buy base volume"):
        DailyBar(
            IID,
            VENUE,
            MarketDataInterval.ONE_DAY,
            TimestampNs(0),
            TimestampNs(86_400_000_000_000),
            TimestampNs(86_400_000_000_000),
            Price(Decimal("10")),
            Price(Decimal("12")),
            Price(Decimal("9")),
            Price(Decimal("11")),
            Quantity(Decimal("100")),
            SOURCE,
            "r1",
            taker_buy_base_volume=Decimal("101"),
        )
