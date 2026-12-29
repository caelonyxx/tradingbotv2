from __future__ import annotations

from decimal import Decimal

import pytest

from momentum_research_lab.domain.enums import SignalDirection
from momentum_research_lab.domain.identifiers import InstrumentId, StrategyId, VenueId
from momentum_research_lab.domain.primitives import Currency, TimestampNs
from momentum_research_lab.strategies.portfolio.completeness import (
    InstrumentEvaluationStatus,
    classify_evaluation,
)
from momentum_research_lab.strategies.portfolio.target_builder import build_target_proposal
from momentum_research_lab.strategies.universe import (
    UniverseInstrument,
    UniverseStatus,
    make_universe_snapshot,
)


def _member(symbol: str, status: UniverseStatus = UniverseStatus.ACTIVE) -> UniverseInstrument:
    return UniverseInstrument(
        InstrumentId(symbol), VenueId("binance_spot"), Currency("USDT"), "SPOT",
        status, "meta-" + symbol if status is UniverseStatus.ACTIVE else None,
    )


def _decision(symbol: str, direction: SignalDirection, *, valid: bool = True):
    from momentum_research_lab.domain.identifiers import DatasetId, DatasetRevisionId
    from momentum_research_lab.features.validity import FeatureValidityStatus
    from momentum_research_lab.strategies.results import StrategyDecision
    from momentum_research_lab.domain.signals import StrategySignal
    status = FeatureValidityStatus.VALID if valid else FeatureValidityStatus.MISSING_OBSERVATION
    signal = (
        StrategySignal(StrategyId("momentum_28d"), "1.0.0", InstrumentId(symbol),
                       TimestampNs(100), direction, True)
        if valid else None
    )
    return StrategyDecision.create(
        strategy_id=StrategyId("momentum_28d"), strategy_version="1.0.0",
        instrument_id=InstrumentId(symbol), venue_id=VenueId("binance_spot"),
        decision_ts_ns=TimestampNs(100), eligible_execution_ts_ns=TimestampNs(86_400_000_000_000),
        signal=signal, momentum_value=0.1 if valid else None, exact_sign=(1 if direction is SignalDirection.LONG else 0) if valid else None,
        validity_status=status, validity_reason_code=None if valid else "MISSING_OBSERVATION",
        validity_reason=None if valid else "required daily bar missing",
        decision_reason="test", feature_result_id="a"*64,
        dataset_id=DatasetId("ds"), dataset_revision_id=DatasetRevisionId("rev"),
        instrument_metadata_revision="meta-" + symbol, universe_revision="universe-1",
        parameter_hash="b"*64, configuration_hash="c"*64, causation_event_id="event-1",
    )


def _universe(*members: UniverseInstrument):
    return make_universe_snapshot(
        revision="universe-1", decision_ts_ns=TimestampNs(100),
        quote_currency=Currency("USDT"), instruments=tuple(members),
    )


def test_invalid_instrument_does_not_contaminate_valid_long_allocation() -> None:
    members = (_member("BTCUSDT"), _member("ETHUSDT"), _member("SOLUSDT"))
    universe = _universe(*members)
    evaluations = (
        classify_evaluation(InstrumentId("BTCUSDT"), UniverseStatus.ACTIVE, _decision("BTCUSDT", SignalDirection.LONG)),
        classify_evaluation(InstrumentId("ETHUSDT"), UniverseStatus.ACTIVE, _decision("ETHUSDT", SignalDirection.LONG, valid=False)),
        classify_evaluation(InstrumentId("SOLUSDT"), UniverseStatus.ACTIVE, _decision("SOLUSDT", SignalDirection.FLAT)),
    )
    result = build_target_proposal(
        universe=universe, evaluations=evaluations, strategy_id=StrategyId("momentum_28d"),
        strategy_version="1.0.0", eligible_execution_ts_ns=TimestampNs(86_400_000_000_000),
        configuration_hash="c"*64,
    )
    assert result.proposal is not None
    weights = {str(k): v.value for k, v in result.proposal.target_weights}
    assert weights == {"BTCUSDT": Decimal(1), "ETHUSDT": Decimal(0), "SOLUSDT": Decimal(0)}
    assert result.proposal.invalid_instrument_count == 1
    assert result.proposal.long_signal_count == 1
    assert result.proposal.flat_signal_count == 1
    assert result.proposal.excluded_instruments[0].reason_code == "MISSING_OBSERVATION"


def test_equal_weight_excludes_invalid_from_denominator_and_is_order_invariant() -> None:
    members = tuple(_member(x) for x in ("BTCUSDT", "ETHUSDT", "SOLUSDT", "XRPUSDT"))
    universe = _universe(*members)
    rows = tuple(
        classify_evaluation(InstrumentId(symbol), UniverseStatus.ACTIVE,
            _decision(symbol, SignalDirection.LONG, valid=symbol != "ETHUSDT"))
        for symbol in ("BTCUSDT", "ETHUSDT", "SOLUSDT", "XRPUSDT")
    )
    first = build_target_proposal(
        universe=universe, evaluations=rows, strategy_id=StrategyId("momentum_28d"),
        strategy_version="1.0.0", eligible_execution_ts_ns=TimestampNs(86_400_000_000_000),
        configuration_hash="c"*64,
    ).proposal
    second = build_target_proposal(
        universe=universe, evaluations=tuple(reversed(rows)), strategy_id=StrategyId("momentum_28d"),
        strategy_version="1.0.0", eligible_execution_ts_ns=TimestampNs(86_400_000_000_000),
        configuration_hash="c"*64,
    ).proposal
    assert first is not None and second is not None
    assert first.proposal_id == second.proposal_id
    weights = {str(k): v.value for k, v in first.target_weights}
    assert weights["ETHUSDT"] == 0
    assert weights["BTCUSDT"] == Decimal("0.3333333333333333333333333333")
    assert weights["SOLUSDT"] == Decimal("0.3333333333333333333333333333")
    assert weights["XRPUSDT"] == Decimal("0.3333333333333333333333333334")
    assert sum(weights.values()) == Decimal(1)


def test_no_valid_long_means_no_proposal() -> None:
    universe = _universe(_member("BTCUSDT"), _member("ETHUSDT"))
    rows = (
        classify_evaluation(InstrumentId("BTCUSDT"), UniverseStatus.ACTIVE, _decision("BTCUSDT", SignalDirection.FLAT)),
        classify_evaluation(InstrumentId("ETHUSDT"), UniverseStatus.ACTIVE, _decision("ETHUSDT", SignalDirection.FLAT)),
    )
    result = build_target_proposal(
        universe=universe, evaluations=rows, strategy_id=StrategyId("momentum_28d"),
        strategy_version="1.0.0", eligible_execution_ts_ns=TimestampNs(86_400_000_000_000),
        configuration_hash="c"*64,
    )
    assert result.proposal is None


def test_all_invalid_means_no_proposal_and_reasons_are_preserved() -> None:
    universe = _universe(_member("BTCUSDT"), _member("ETHUSDT"))
    rows = tuple(
        classify_evaluation(InstrumentId(symbol), UniverseStatus.ACTIVE, _decision(symbol, SignalDirection.FLAT, valid=False))
        for symbol in ("BTCUSDT", "ETHUSDT")
    )
    result = build_target_proposal(
        universe=universe, evaluations=rows, strategy_id=StrategyId("momentum_28d"),
        strategy_version="1.0.0", eligible_execution_ts_ns=TimestampNs(86_400_000_000_000),
        configuration_hash="c"*64,
    )
    assert result.proposal is None
    assert result.reason == "ALL_ACTIVE_INSTRUMENTS_INVALID"


def test_no_active_instruments_is_not_zero_portfolio() -> None:
    universe = _universe(_member("BTCUSDT", UniverseStatus.NOT_YET_LISTED))
    result = build_target_proposal(
        universe=universe, evaluations=(
            classify_evaluation(InstrumentId("BTCUSDT"), UniverseStatus.NOT_YET_LISTED, None),
        ), strategy_id=StrategyId("momentum_28d"), strategy_version="1.0.0",
        eligible_execution_ts_ns=TimestampNs(86_400_000_000_000), configuration_hash="c"*64,
    )
    assert result.proposal is None
    assert result.status.value == "NO_ELIGIBLE_INSTRUMENTS"


def test_wrong_instrument_decision_is_rejected() -> None:
    with pytest.raises(ValueError, match="does not match"):
        classify_evaluation(InstrumentId("BTCUSDT"), UniverseStatus.ACTIVE,
                            _decision("ETHUSDT", SignalDirection.LONG))



def test_non_usdt_instrument_is_explicitly_ineligible_and_zero_weight() -> None:
    btc = _member("BTCUSDT")
    other_quote = UniverseInstrument(
        InstrumentId("ETHBTC"), VenueId("binance_spot"), Currency("BTC"), "SPOT",
        UniverseStatus.ACTIVE, "meta-ETHBTC",
    )
    universe = _universe(btc, other_quote)
    from momentum_research_lab.strategies.portfolio.completeness import classify_evaluation
    evaluations = (
        classify_evaluation(InstrumentId("BTCUSDT"), UniverseStatus.ACTIVE,
                            _decision("BTCUSDT", SignalDirection.LONG)),
        classify_evaluation(InstrumentId("ETHBTC"), UniverseStatus.INCOMPATIBLE_QUOTE_CURRENCY, None),
    )
    result = build_target_proposal(
        universe=universe, evaluations=evaluations, strategy_id=StrategyId("momentum_28d"),
        strategy_version="1.0.0", eligible_execution_ts_ns=TimestampNs(86_400_000_000_000),
        configuration_hash="c"*64,
    )
    assert result.proposal is not None
    weights = {str(k): v.value for k, v in result.proposal.target_weights}
    assert weights == {"BTCUSDT": Decimal(1), "ETHBTC": Decimal(0)}
    assert result.proposal.excluded_instruments[0].reason_code == "INCOMPATIBLE_QUOTE_CURRENCY"


def test_pit_metadata_missing_is_unknown_not_active() -> None:
    from momentum_research_lab.data.instruments.history import MetadataLookupResult, MetadataLookupStatus
    from momentum_research_lab.domain.instruments import InstrumentIdentity
    from momentum_research_lab.domain.primitives import Currency
    from momentum_research_lab.strategies.universe import universe_instrument_from_pit
    identity = InstrumentIdentity(
        InstrumentId("BTCUSDT"), VenueId("binance_spot"), "BTCUSDT",
        Currency("BTC"), Currency("USDT"), "BTCUSDT",
    )
    member = universe_instrument_from_pit(
        identity, MetadataLookupResult(MetadataLookupStatus.UNKNOWN_AVAILABILITY, None),
        decision_ts_ns=TimestampNs(100), expected_quote_currency=Currency("USDT"),
    )
    assert member.status is UniverseStatus.UNKNOWN_STATUS
    assert member.metadata_revision is None


def test_future_listing_boundary_is_not_yet_listed() -> None:
    future_listing = UniverseInstrument(
        InstrumentId("NEWUSDT"), VenueId("binance_spot"), Currency("USDT"), "SPOT",
        UniverseStatus.ACTIVE, "meta-NEWUSDT", listing_at_ns=TimestampNs(200),
    )
    universe = _universe(future_listing)
    assert universe.configured_instruments[0].status is UniverseStatus.NOT_YET_LISTED
