"""Tests for Stage 5-to-Stage 7 instrument eligibility integration."""

from decimal import Decimal

import pytest

from momentum_research_lab.domain.enums import SignalDirection
from momentum_research_lab.domain.identifiers import (
    DatasetId,
    DatasetRevisionId,
    InstrumentId,
    StrategyId,
    VenueId,
)
from momentum_research_lab.domain.primitives import Currency, Money, TimestampNs
from momentum_research_lab.domain.signals import StrategySignal
from momentum_research_lab.features.validity import FeatureValidityStatus
from momentum_research_lab.optimization.constraints import (
    AllocationWeight,
    ConstraintConfiguration,
    ConstraintEvaluationInput,
    ConstraintOutcome,
    InstrumentEligibility,
    PortfolioConstraintEvaluator,
)
from momentum_research_lab.optimization.eligibility import build_instrument_eligibility
from momentum_research_lab.strategies.multi_instrument import InstrumentExclusion
from momentum_research_lab.strategies.results import StrategyDecision

USDT = Currency("USDT")
NOW = TimestampNs(1_000)
A = InstrumentId("BTCUSDT")
B = InstrumentId("ETHUSDT")
C = InstrumentId("SOLUSDT")
D = InstrumentId("XRPUSDT")
STRATEGY = StrategyId("momentum_28d")
VENUE = VenueId("binance_spot")


def decision(instrument_id: InstrumentId, direction: SignalDirection) -> StrategyDecision:
    sign = 1 if direction is SignalDirection.LONG else 0
    signal = StrategySignal(
        STRATEGY,
        "1.0.0",
        instrument_id,
        NOW,
        direction,
        True,
        Decimal("0.25"),
        ("feature-reference",),
    )
    return StrategyDecision.create(
        strategy_id=STRATEGY,
        strategy_version="1.0.0",
        instrument_id=instrument_id,
        venue_id=VENUE,
        decision_ts_ns=NOW,
        eligible_execution_ts_ns=TimestampNs(2_000),
        signal=signal,
        momentum_value=0.25,
        exact_sign=sign,
        validity_status=FeatureValidityStatus.VALID,
        validity_reason_code=None,
        validity_reason=None,
        decision_reason="valid reference fixture",
        feature_result_id="a" * 64,
        dataset_id=DatasetId("daily-bars"),
        dataset_revision_id=DatasetRevisionId("revision-1"),
        instrument_metadata_revision="metadata-1",
        universe_revision="universe-1",
        parameter_hash="b" * 64,
        configuration_hash="c" * 64,
        causation_event_id="event-1",
    )


def invalid_decision(instrument_id: InstrumentId) -> StrategyDecision:
    return StrategyDecision.create(
        strategy_id=STRATEGY,
        strategy_version="1.0.0",
        instrument_id=instrument_id,
        venue_id=VENUE,
        decision_ts_ns=NOW,
        eligible_execution_ts_ns=TimestampNs(2_000),
        signal=None,
        momentum_value=None,
        exact_sign=None,
        validity_status=FeatureValidityStatus.INVALID_INPUT,
        validity_reason_code="INVALID_FEATURE",
        validity_reason="required feature is invalid",
        decision_reason="invalid feature fixture",
        feature_result_id="d" * 64,
        dataset_id=DatasetId("daily-bars"),
        dataset_revision_id=DatasetRevisionId("revision-1"),
        instrument_metadata_revision="metadata-1",
        universe_revision="universe-1",
        parameter_hash="b" * 64,
        configuration_hash="c" * 64,
        causation_event_id="event-2",
    )


def test_stage_five_decisions_and_exclusions_map_without_changing_precedence() -> None:
    states = build_instrument_eligibility(
        (D, C, B, A),
        (decision(A, SignalDirection.LONG), decision(B, SignalDirection.FLAT), invalid_decision(C)),
        (
            InstrumentExclusion(
                D,
                "UNKNOWN_STATUS",
                "historical eligibility is unknown",
                ("e" * 64,),
            ),
        ),
        decision_timestamp=NOW,
    )
    assert tuple(item.instrument_id for item in states) == (A, B, C, D)
    assert states[0].valid and states[0].signal_direction is SignalDirection.LONG
    assert states[0].source_decision_id == decision(A, SignalDirection.LONG).decision_id
    assert states[0].source_feature_result_id == "a" * 64
    assert states[1].valid and states[1].signal_direction is SignalDirection.FLAT
    assert states[1].source_decision_id == decision(B, SignalDirection.FLAT).decision_id
    assert not states[2].valid
    assert states[2].reason_code == "INVALID_FEATURE"
    assert states[2].source_decision_id == invalid_decision(C).decision_id
    assert states[2].source_feature_result_id == "d" * 64
    assert not states[3].valid
    assert states[3].reason_code == "UNKNOWN_STATUS"
    assert states[3].source_exclusion_refs == ("e" * 64,)
    evaluator = PortfolioConstraintEvaluator(ConstraintConfiguration("v1", ()))
    report = evaluator.evaluate(
        ConstraintEvaluationInput(
            NOW,
            "snapshot-1",
            (
                AllocationWeight(A, Decimal("0.5")),
                AllocationWeight(B, Decimal(0)),
                AllocationWeight(C, Decimal(0)),
                AllocationWeight(D, Decimal(0)),
            ),
            (),
            states,
            Money(Decimal("1000"), USDT),
            Money(Decimal("500"), USDT),
        )
    )
    assert report.outcome is ConstraintOutcome.SATISFIED


def test_missing_stage_five_decision_becomes_explicit_invalid_eligibility() -> None:
    states = build_instrument_eligibility((A,), (), decision_timestamp=NOW)
    assert states == (
        InstrumentEligibility(
            A,
            False,
            None,
            "MISSING_DECISION",
            "No Stage 5 strategy decision or explicit exclusion was supplied",
        ),
    )


def test_duplicate_or_foreign_stage_five_records_are_rejected() -> None:
    with pytest.raises(ValueError, match="configured instrument IDs"):
        build_instrument_eligibility((A, A), (), decision_timestamp=NOW)
    with pytest.raises(ValueError, match="unique instrument IDs"):
        build_instrument_eligibility(
            (A,), (decision(A, SignalDirection.LONG),) * 2, decision_timestamp=NOW
        )
    with pytest.raises(ValueError, match="configured universe"):
        build_instrument_eligibility(
            (A,), (decision(B, SignalDirection.LONG),), decision_timestamp=NOW
        )
    with pytest.raises(ValueError, match="both a strategy decision and an exclusion"):
        build_instrument_eligibility(
            (A,),
            (decision(A, SignalDirection.LONG),),
            (InstrumentExclusion(A, "INVALID", "duplicate exclusion"),),
            decision_timestamp=NOW,
        )


def test_future_stage_five_decision_is_rejected_as_noncausal() -> None:
    with pytest.raises(ValueError, match="future Stage 5 decision"):
        build_instrument_eligibility(
            (A,),
            (decision(A, SignalDirection.LONG),),
            decision_timestamp=TimestampNs(999),
        )
