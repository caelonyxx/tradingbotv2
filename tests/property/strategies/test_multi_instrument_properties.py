from __future__ import annotations

from decimal import ROUND_DOWN, Decimal

from hypothesis import given, settings
from hypothesis import strategies as st

from momentum_research_lab.domain.enums import InstrumentStatus, SignalDirection
from momentum_research_lab.domain.identifiers import (
    DatasetId,
    DatasetRevisionId,
    InstrumentId,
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
from momentum_research_lab.domain.signals import StrategySignal
from momentum_research_lab.features.validity import FeatureValidityStatus
from momentum_research_lab.strategies.multi_instrument import (
    MultiInstrumentProposalEngine,
    UniverseInstrument,
)
from momentum_research_lab.strategies.results import StrategyDecision

SYMBOLS = ("BTCUSDT", "ETHUSDT", "SOLUSDT", "BNBUSDT", "XRPUSDT")
STRATEGY = StrategyId("momentum_28d")
DATASET = DatasetId("daily-bars")
REVISION = DatasetRevisionId("revision-a")
VENUE = VenueId("binance_spot")
DECISION = TimestampNs(1_000)
CUTOFF = TimestampNs(1_500)
EXECUTION = TimestampNs(86_400_000_000_000)
CONFIG_HASH = "a" * 64
UNIVERSE_REVISION = "universe-r1"
QUANTUM = Decimal("0.000000000001")


def _member(symbol: str) -> UniverseInstrument:
    instrument_id = InstrumentId(symbol)
    identity = InstrumentIdentity(
        instrument_id=instrument_id,
        venue_id=VENUE,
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
        status=InstrumentStatus.ACTIVE,
        source_id=SourceId("hypothesis-fixture"),
        constraints=InstrumentConstraints(),
        knowledge_ts_ns=TimestampNs(100),
        revision_seq=1,
        historical_evidence=True,
        listing_at_ns=TimestampNs(0),
    )
    return UniverseInstrument(identity, metadata)


def _decision(symbol: str) -> StrategyDecision:
    instrument_id = InstrumentId(symbol)
    signal = StrategySignal(
        strategy_id=STRATEGY,
        strategy_version="1.0.0",
        instrument_id=instrument_id,
        decision_ts_ns=DECISION,
        signal_direction=SignalDirection.LONG,
        valid=True,
        signal_value=None,
        source_feature_refs=("b" * 64,),
    )
    return StrategyDecision.create(
        strategy_id=STRATEGY,
        strategy_version="1.0.0",
        instrument_id=instrument_id,
        venue_id=VENUE,
        decision_ts_ns=DECISION,
        eligible_execution_ts_ns=EXECUTION,
        signal=signal,
        momentum_value=0.1,
        exact_sign=1,
        validity_status=FeatureValidityStatus.VALID,
        validity_reason_code=None,
        validity_reason=None,
        decision_reason="property-fixture",
        feature_result_id="b" * 64,
        dataset_id=DATASET,
        dataset_revision_id=REVISION,
        instrument_metadata_revision=f"metadata-{symbol}",
        universe_revision=UNIVERSE_REVISION,
        parameter_hash="c" * 64,
        configuration_hash=CONFIG_HASH,
        causation_event_id=f"event-{symbol}",
    )


def _propose(symbols: tuple[str, ...]):
    engine = MultiInstrumentProposalEngine()
    return engine.propose(
        tuple(_member(symbol) for symbol in symbols),
        tuple(_decision(symbol) for symbol in symbols),
        strategy_id=str(STRATEGY),
        strategy_version="1.0.0",
        decision_ts_ns=DECISION,
        snapshot_cutoff_ns=CUTOFF,
        eligible_execution_ts_ns=EXECUTION,
        dataset_id=str(DATASET),
        dataset_revision_id=str(REVISION),
        configuration_hash=CONFIG_HASH,
        universe_revision=UNIVERSE_REVISION,
    )


@given(st.lists(st.sampled_from(SYMBOLS), min_size=1, max_size=5, unique=True))
@settings(max_examples=50, deadline=None)
def test_all_long_allocation_is_permutation_invariant_and_bounded(
    generated: list[str],
) -> None:
    symbols = tuple(generated)
    forward = _propose(symbols)
    reverse = _propose(tuple(reversed(symbols)))
    assert forward.proposal is not None
    assert reverse.proposal is not None
    assert forward.proposal.proposal_id == reverse.proposal.proposal_id
    assert forward.proposal.weights == reverse.proposal.weights
    expected = (Decimal(1) / Decimal(len(symbols))).quantize(
        QUANTUM, rounding=ROUND_DOWN
    )
    assert all(weight.value == expected for _, weight in forward.proposal.weights)
    assert sum((weight.value for _, weight in forward.proposal.weights), Decimal(0)) <= 1
