from __future__ import annotations

from decimal import Decimal

from momentum_research_lab.domain.enums import MarketDataInterval, SignalDirection
from momentum_research_lab.domain.identifiers import (
    DatasetId,
    DatasetRevisionId,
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
from momentum_research_lab.domain.primitives import Currency, TimestampNs
from momentum_research_lab.engine.scheduler.barrier import BarrierStatus, SimulationBarrier
from momentum_research_lab.features.metadata import FeatureValueType
from momentum_research_lab.features.parameters import FeatureParameterSchema
from momentum_research_lab.features.price.momentum import Momentum28Feature
from momentum_research_lab.features.registry import FeatureRegistry
from momentum_research_lab.features.results import FeatureResult
from momentum_research_lab.features.validity import FeatureValidity, FeatureValidityStatus
from momentum_research_lab.strategies.context import StrategyContext
from momentum_research_lab.strategies.momentum_28d.config import MOMENTUM_28D_PARAMETER_SCHEMA
from momentum_research_lab.strategies.momentum_28d.strategy import (
    MOMENTUM_FEATURE_ID,
    MOMENTUM_FEATURE_VERSION,
    Momentum28Strategy,
)
from momentum_research_lab.strategies.multi_instrument import (
    MultiInstrumentProposalEngine,
    MultiInstrumentStrategyEngine,
    UniverseInstrument,
)
from momentum_research_lab.strategies.registry import StrategyRegistry

DAY_NS = 86_400_000_000_000
DECISION_NS = TimestampNs(29 * DAY_NS + 5)
EXECUTION_NS = TimestampNs(30 * DAY_NS)
SNAPSHOT_CUTOFF_NS = TimestampNs(2_000)
STRATEGY_ID = StrategyId("momentum_28d")
STRATEGY_VERSION = "1.0.0"
VENUE_ID = VenueId("binance_spot")
DATASET_ID = DatasetId("daily-bars")
DATASET_REVISION_ID = DatasetRevisionId("daily-rev-1")
CONFIGURATION_HASH = "a" * 64
UNIVERSE_REVISION = "universe-r1"
PARAMETERS = {
    "lookback_period": 28,
    "long_threshold": Decimal("0"),
    "decision_interval": "1d",
    "missing_data_policy": "REQUIRE_CONTIGUOUS_DAILY_OBSERVATIONS",
}


def _feature_result(
    symbol: str,
    *,
    sign: int | None,
    value: float | None,
) -> FeatureResult:
    valid = sign is not None
    status = (
        FeatureValidityStatus.VALID
        if valid
        else FeatureValidityStatus.WARMING_UP
    )
    return FeatureResult.create(
        feature_id=MOMENTUM_FEATURE_ID,
        feature_version=MOMENTUM_FEATURE_VERSION,
        instrument_id=InstrumentId(symbol),
        venue_id=VENUE_ID,
        interval=MarketDataInterval.ONE_DAY,
        observation_ts_ns=TimestampNs(29 * DAY_NS),
        available_at_ns=DECISION_NS,
        computed_at_ns=DECISION_NS,
        value=value if valid else None,
        value_type=FeatureValueType.NUMERIC,
        unit="decimal_return",
        validity=(
            FeatureValidity(status)
            if valid
            else FeatureValidity(
                status,
                "WARMUP_INCOMPLETE",
                "29 contiguous closes are not available",
            )
        ),
        parameter_hash="b" * 64,
        configuration_hash=CONFIGURATION_HASH,
        numerical_policy_version="numeric-v1",
        implementation_version="1.0.0",
        dataset_id=DATASET_ID,
        dataset_revision_id=DATASET_REVISION_ID,
        lineage_digest="d" * 64,
        input_count=29,
        warmup_required=29,
        warmup_observed=29 if valid else 0,
        exact_sign=sign,
    )


def _context(symbol: str, result: FeatureResult) -> StrategyContext:
    return StrategyContext(
        strategy_id=STRATEGY_ID,
        strategy_version=STRATEGY_VERSION,
        instrument_id=InstrumentId(symbol),
        venue_id=VENUE_ID,
        interval=MarketDataInterval.ONE_DAY,
        quote_currency=Currency("USDT"),
        instrument_type="SPOT",
        decision_ts_ns=DECISION_NS,
        eligible_execution_ts_ns=EXECUTION_NS,
        feature_results=(result,),
        dataset_id=DATASET_ID,
        dataset_revision_id=DATASET_REVISION_ID,
        instrument_metadata_revision=f"metadata-{symbol}",
        universe_revision=UNIVERSE_REVISION,
        configuration_hash=CONFIGURATION_HASH,
        run_id=RunId("multi-instrument-run"),
        causation_event_id=f"bar-close-{symbol}",
    )


def _universe_member(symbol: str) -> UniverseInstrument:
    instrument_id = InstrumentId(symbol)
    identity = InstrumentIdentity(
        instrument_id=instrument_id,
        venue_id=VENUE_ID,
        canonical_symbol=f"{symbol[:3]}/USDT",
        base_currency=Currency(symbol[:3]),
        quote_currency=Currency("USDT"),
        venue_symbol=symbol,
    )
    metadata = InstrumentMetadataRecord(
        instrument_id=instrument_id,
        valid_from_ns=TimestampNs(0),
        valid_to_ns=None,
        as_of_ingest_ns=TimestampNs(100),
        revision_id=f"metadata-{symbol}",
        status=__import__(
            "momentum_research_lab.domain.enums",
            fromlist=["InstrumentStatus"],
        ).InstrumentStatus.ACTIVE,
        source_id=SourceId("integration-fixture"),
        constraints=InstrumentConstraints(),
        knowledge_ts_ns=TimestampNs(100),
        revision_seq=1,
        historical_evidence=True,
        listing_at_ns=TimestampNs(0),
    )
    return UniverseInstrument(identity, metadata)


def test_real_momentum_strategy_flows_through_barrier_and_multi_instrument_proposal() -> None:
    feature_registry = FeatureRegistry()
    feature_registry.register(Momentum28Feature(), FeatureParameterSchema())
    strategy_registry = StrategyRegistry(feature_registry)
    strategy_registry.register(
        Momentum28Strategy(),
        MOMENTUM_28D_PARAMETER_SCHEMA,
        PARAMETERS,
    )
    contexts = (
        _context("BTCUSDT", _feature_result("BTCUSDT", sign=1, value=0.10)),
        _context("ETHUSDT", _feature_result("ETHUSDT", sign=None, value=None)),
        _context("SOLUSDT", _feature_result("SOLUSDT", sign=0, value=0.0)),
    )
    barrier = SimulationBarrier(
        "daily-29",
        DECISION_NS,
        BarrierStatus.COMPLETED,
        processed_event_count=3,
    )
    evaluation = MultiInstrumentStrategyEngine(strategy_registry).evaluate_after_barrier(
        barrier,
        contexts,
    )
    assert len(evaluation.decisions) == 3
    assert not evaluation.failures
    by_id = {str(item.instrument_id): item for item in evaluation.decisions}
    assert by_id["BTCUSDT"].signal_direction is SignalDirection.LONG
    assert by_id["SOLUSDT"].signal_direction is SignalDirection.FLAT
    assert not by_id["ETHUSDT"].is_valid

    outcome = MultiInstrumentProposalEngine().propose(
        tuple(_universe_member(symbol) for symbol in ("SOLUSDT", "ETHUSDT", "BTCUSDT")),
        evaluation.decisions,
        strategy_id=str(STRATEGY_ID),
        strategy_version=STRATEGY_VERSION,
        decision_ts_ns=DECISION_NS,
        snapshot_cutoff_ns=SNAPSHOT_CUTOFF_NS,
        eligible_execution_ts_ns=EXECUTION_NS,
        dataset_id=str(DATASET_ID),
        dataset_revision_id=str(DATASET_REVISION_ID),
        configuration_hash=CONFIGURATION_HASH,
        universe_revision=UNIVERSE_REVISION,
    )
    assert outcome.proposal is not None
    assert outcome.audit.configured_count == 3
    assert outcome.audit.eligible_count == 3
    assert outcome.audit.valid_count == 2
    assert outcome.audit.invalid_count == 1
    assert outcome.audit.long_count == 1
    assert outcome.audit.flat_count == 1
    weights = {str(key): value.value for key, value in outcome.proposal.weights}
    assert weights == {
        "BTCUSDT": Decimal("1.000000000000"),
        "ETHUSDT": Decimal(0),
        "SOLUSDT": Decimal(0),
    }
    assert outcome.exclusions[0].instrument_id == InstrumentId("ETHUSDT")
    assert outcome.exclusions[0].reason_code == "WARMUP_INCOMPLETE"
    assert outcome.exclusions[0].feature_result_refs == (
        by_id["ETHUSDT"].feature_result_id,
    )
