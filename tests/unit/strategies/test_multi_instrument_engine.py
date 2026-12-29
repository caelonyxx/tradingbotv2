from __future__ import annotations

from decimal import Decimal

import pytest

from momentum_research_lab.data.instruments.history import (
    MetadataLookupResult,
    MetadataLookupStatus,
)
from momentum_research_lab.domain.enums import InstrumentStatus, SignalDirection
from momentum_research_lab.domain.identifiers import (
    DatasetId,
    DatasetRevisionId,
    SourceId,
    InstrumentId,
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
from momentum_research_lab.strategies.portfolio.completeness import classify_evaluation
from momentum_research_lab.strategies.portfolio.proposals import ProposalStatus
from momentum_research_lab.strategies.portfolio.target_builder import build_target_proposal
from momentum_research_lab.strategies.results import StrategyDecision
from momentum_research_lab.strategies.universe import (
    UniverseInstrument,
    UniverseStatus,
    make_universe_snapshot,
    universe_instrument_from_pit,
)

EXECUTION_TS = TimestampNs(86_400_000_000_000)
CONFIGURATION_HASH = "c" * 64


def _member(
    symbol: str,
    status: UniverseStatus = UniverseStatus.ACTIVE,
) -> UniverseInstrument:
    return UniverseInstrument(
        InstrumentId(symbol),
        VenueId("binance_spot"),
        Currency("USDT"),
        "SPOT",
        status,
        "meta-" + symbol if status is UniverseStatus.ACTIVE else None,
    )


def _decision(
    symbol: str,
    direction: SignalDirection,
    *,
    valid: bool = True,
) -> StrategyDecision:
    status = (
        FeatureValidityStatus.VALID
        if valid
        else FeatureValidityStatus.MISSING_OBSERVATION
    )
    signal = (
        StrategySignal(
            StrategyId("momentum_28d"),
            "1.0.0",
            InstrumentId(symbol),
            TimestampNs(100),
            direction,
            True,
        )
        if valid
        else None
    )
    return StrategyDecision.create(
        strategy_id=StrategyId("momentum_28d"),
        strategy_version="1.0.0",
        instrument_id=InstrumentId(symbol),
        venue_id=VenueId("binance_spot"),
        decision_ts_ns=TimestampNs(100),
        eligible_execution_ts_ns=EXECUTION_TS,
        signal=signal,
        momentum_value=0.1 if valid else None,
        exact_sign=(1 if direction is SignalDirection.LONG else 0) if valid else None,
        validity_status=status,
        validity_reason_code=None if valid else "MISSING_OBSERVATION",
        validity_reason=None if valid else "required daily bar missing",
        decision_reason="test",
        feature_result_id="a" * 64,
        dataset_id=DatasetId("ds"),
        dataset_revision_id=DatasetRevisionId("rev"),
        instrument_metadata_revision="meta-" + symbol,
        universe_revision="universe-1",
        parameter_hash="b" * 64,
        configuration_hash=CONFIGURATION_HASH,
        causation_event_id="event-1",
    )


def _universe(*members: UniverseInstrument):
    return make_universe_snapshot(
        revision="universe-1",
        decision_ts_ns=TimestampNs(100),
        quote_currency=Currency("USDT"),
        instruments=tuple(members),
    )


def _build(universe, evaluations):
    return build_target_proposal(
        universe=universe,
        evaluations=evaluations,
        strategy_id=StrategyId("momentum_28d"),
        strategy_version="1.0.0",
        eligible_execution_ts_ns=EXECUTION_TS,
        configuration_hash=CONFIGURATION_HASH,
    )


def test_invalid_instrument_does_not_contaminate_valid_long_allocation() -> None:
    universe = _universe(
        _member("BTCUSDT"),
        _member("ETHUSDT"),
        _member("SOLUSDT"),
    )
    evaluations = (
        classify_evaluation(
            InstrumentId("BTCUSDT"),
            UniverseStatus.ACTIVE,
            _decision("BTCUSDT", SignalDirection.LONG),
        ),
        classify_evaluation(
            InstrumentId("ETHUSDT"),
            UniverseStatus.ACTIVE,
            _decision("ETHUSDT", SignalDirection.LONG, valid=False),
        ),
        classify_evaluation(
            InstrumentId("SOLUSDT"),
            UniverseStatus.ACTIVE,
            _decision("SOLUSDT", SignalDirection.FLAT),
        ),
    )
    result = _build(universe, evaluations)
    assert result.proposal is not None
    weights = {str(key): value.value for key, value in result.proposal.target_weights}
    assert weights == {
        "BTCUSDT": Decimal(1),
        "ETHUSDT": Decimal(0),
        "SOLUSDT": Decimal(0),
    }
    assert result.proposal.invalid_instrument_count == 1
    assert result.proposal.long_signal_count == 1
    assert result.proposal.flat_signal_count == 1
    assert result.proposal.excluded_instruments[0].reason_code == "MISSING_OBSERVATION"


def test_equal_weight_excludes_invalid_from_denominator_and_is_order_invariant() -> None:
    symbols = ("BTCUSDT", "ETHUSDT", "SOLUSDT", "XRPUSDT")
    universe = _universe(*tuple(_member(symbol) for symbol in symbols))
    rows = tuple(
        classify_evaluation(
            InstrumentId(symbol),
            UniverseStatus.ACTIVE,
            _decision(
                symbol,
                SignalDirection.LONG,
                valid=symbol != "ETHUSDT",
            ),
        )
        for symbol in symbols
    )
    first = _build(universe, rows).proposal
    second = _build(universe, tuple(reversed(rows))).proposal
    assert first is not None and second is not None
    assert first.proposal_id == second.proposal_id
    weights = {str(key): value.value for key, value in first.target_weights}
    assert weights["ETHUSDT"] == 0
    assert weights["BTCUSDT"] == Decimal("0.3333333333333333333333333333")
    assert weights["SOLUSDT"] == Decimal("0.3333333333333333333333333333")
    assert weights["XRPUSDT"] == Decimal("0.3333333333333333333333333334")
    assert sum(weights.values()) == Decimal(1)


def test_no_valid_long_means_no_proposal() -> None:
    universe = _universe(_member("BTCUSDT"), _member("ETHUSDT"))
    rows = (
        classify_evaluation(
            InstrumentId("BTCUSDT"),
            UniverseStatus.ACTIVE,
            _decision("BTCUSDT", SignalDirection.FLAT),
        ),
        classify_evaluation(
            InstrumentId("ETHUSDT"),
            UniverseStatus.ACTIVE,
            _decision("ETHUSDT", SignalDirection.FLAT),
        ),
    )
    result = _build(universe, rows)
    assert result.proposal is None
    assert result.status is ProposalStatus.NO_VALID_LONG_SIGNALS


def test_all_invalid_means_no_proposal_and_reasons_are_preserved() -> None:
    universe = _universe(_member("BTCUSDT"), _member("ETHUSDT"))
    rows = tuple(
        classify_evaluation(
            InstrumentId(symbol),
            UniverseStatus.ACTIVE,
            _decision(symbol, SignalDirection.FLAT, valid=False),
        )
        for symbol in ("BTCUSDT", "ETHUSDT")
    )
    result = _build(universe, rows)
    assert result.proposal is None
    assert result.reason == "ALL_ACTIVE_INSTRUMENTS_INVALID"


def test_no_active_instruments_is_not_zero_portfolio() -> None:
    universe = _universe(_member("BTCUSDT", UniverseStatus.NOT_YET_LISTED))
    rows = (
        classify_evaluation(
            InstrumentId("BTCUSDT"),
            UniverseStatus.NOT_YET_LISTED,
            None,
        ),
    )
    result = _build(universe, rows)
    assert result.proposal is None
    assert result.status is ProposalStatus.NO_ELIGIBLE_INSTRUMENTS


def test_wrong_instrument_decision_is_rejected() -> None:
    with pytest.raises(ValueError, match="does not match"):
        classify_evaluation(
            InstrumentId("BTCUSDT"),
            UniverseStatus.ACTIVE,
            _decision("ETHUSDT", SignalDirection.LONG),
        )


def test_non_usdt_instrument_is_explicitly_ineligible_and_zero_weight() -> None:
    btc = _member("BTCUSDT")
    eth_btc = UniverseInstrument(
        InstrumentId("ETHBTC"),
        VenueId("binance_spot"),
        Currency("BTC"),
        "SPOT",
        UniverseStatus.ACTIVE,
        "meta-ETHBTC",
    )
    universe = _universe(btc, eth_btc)
    rows = (
        classify_evaluation(
            InstrumentId("BTCUSDT"),
            UniverseStatus.ACTIVE,
            _decision("BTCUSDT", SignalDirection.LONG),
        ),
        classify_evaluation(
            InstrumentId("ETHBTC"),
            UniverseStatus.INCOMPATIBLE_QUOTE_CURRENCY,
            None,
        ),
    )
    result = _build(universe, rows)
    assert result.proposal is not None
    weights = {str(key): value.value for key, value in result.proposal.target_weights}
    assert weights == {"BTCUSDT": Decimal(1), "ETHBTC": Decimal(0)}
    assert result.proposal.excluded_instruments[0].reason_code == (
        "INCOMPATIBLE_QUOTE_CURRENCY"
    )


def test_pit_metadata_missing_is_unknown_not_active() -> None:
    identity = InstrumentIdentity(
        InstrumentId("BTCUSDT"),
        VenueId("binance_spot"),
        "BTCUSDT",
        Currency("BTC"),
        Currency("USDT"),
        "BTCUSDT",
    )
    member = universe_instrument_from_pit(
        identity,
        MetadataLookupResult(MetadataLookupStatus.UNKNOWN_AVAILABILITY, None),
        decision_ts_ns=TimestampNs(100),
        expected_quote_currency=Currency("USDT"),
    )
    assert member.status is UniverseStatus.UNKNOWN_STATUS
    assert member.metadata_revision is None


def test_future_listing_boundary_is_not_yet_listed() -> None:
    future_listing = UniverseInstrument(
        InstrumentId("NEWUSDT"),
        VenueId("binance_spot"),
        Currency("USDT"),
        "SPOT",
        UniverseStatus.ACTIVE,
        "meta-NEWUSDT",
        listing_at_ns=TimestampNs(200),
    )
    universe = _universe(future_listing)
    assert universe.configured_instruments[0].status is UniverseStatus.NOT_YET_LISTED



def test_pit_active_metadata_is_required_for_active_universe_member() -> None:
    identity = InstrumentIdentity(
        InstrumentId("BTCUSDT"),
        VenueId("binance_spot"),
        "BTCUSDT",
        Currency("BTC"),
        Currency("USDT"),
        "BTCUSDT",
    )
    record = InstrumentMetadataRecord(
        instrument_id=identity.instrument_id,
        valid_from_ns=TimestampNs(0),
        valid_to_ns=None,
        as_of_ingest_ns=TimestampNs(10),
        revision_id="metadata-r1",
        status=InstrumentStatus.ACTIVE,
        source_id=SourceId("binance"),
        constraints=InstrumentConstraints(),
        knowledge_ts_ns=TimestampNs(10),
        listing_at_ns=TimestampNs(0),
    )
    member = universe_instrument_from_pit(
        identity,
        MetadataLookupResult(MetadataLookupStatus.FOUND, record),
        decision_ts_ns=TimestampNs(100),
        expected_quote_currency=Currency("USDT"),
    )
    assert member.status is UniverseStatus.ACTIVE
    assert member.metadata_revision == "metadata-r1"
