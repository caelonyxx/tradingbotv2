"""Stage 5.4 universe isolation, completeness and deterministic allocation tests."""

from dataclasses import replace
from decimal import Decimal
from types import SimpleNamespace

import pytest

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
from momentum_research_lab.domain.primitives import Currency, PortfolioWeight, TimestampNs
from momentum_research_lab.domain.signals import StrategySignal
from momentum_research_lab.engine.scheduler.barrier import BarrierStatus, SimulationBarrier
from momentum_research_lab.features.validity import FeatureValidityStatus
from momentum_research_lab.strategies.multi_instrument import (
    AllocationAudit,
    CompletenessPolicy,
    InstrumentExclusion,
    MultiInstrumentEvaluation,
    MultiInstrumentProposalEngine,
    MultiInstrumentStrategyEngine,
    ProposalOutcome,
    TargetPortfolioProposal,
    UniverseEligibility,
    UniverseInstrument,
    classify_universe_member,
    resolve_universe,
)
from momentum_research_lab.strategies.results import StrategyDecision
from momentum_research_lab.strategies.validation import StrategyInputError

DECISION = TimestampNs(1_000)
CUTOFF = TimestampNs(1_500)
EXECUTION = TimestampNs(86_400_000_000_000)
DATASET = DatasetId("daily-bars")
REVISION = DatasetRevisionId("revision-a")
STRATEGY = StrategyId("momentum_28d")
VENUE = VenueId("binance_spot")
CONFIG_HASH = "a" * 64
UNIVERSE_REVISION = "universe-r1"
ZERO_TS = TimestampNs(0)


def member(
    symbol: str,
    *,
    status: InstrumentStatus = InstrumentStatus.ACTIVE,
    quote: str = "USDT",
    historical: bool = True,
    listing: TimestampNs | None = ZERO_TS,
    delisted: TimestampNs | None = None,
    valid_to: TimestampNs | None = None,
) -> UniverseInstrument:
    instrument_id = InstrumentId(symbol)
    identity = InstrumentIdentity(
        instrument_id=instrument_id,
        venue_id=VENUE,
        canonical_symbol=f"{symbol}/{quote}",
        base_currency=Currency(symbol[:3]),
        quote_currency=Currency(quote),
        venue_symbol=f"{symbol[:3]}{quote}",
    )
    metadata = InstrumentMetadataRecord(
        instrument_id=instrument_id,
        valid_from_ns=TimestampNs(0),
        valid_to_ns=valid_to,
        as_of_ingest_ns=TimestampNs(100),
        revision_id=f"metadata-{symbol}",
        status=status,
        source_id=SourceId("fixture"),
        constraints=InstrumentConstraints(),
        knowledge_ts_ns=TimestampNs(100),
        revision_seq=1,
        historical_evidence=historical,
        listing_at_ns=listing,
        delisted_at_ns=delisted,
    )
    return UniverseInstrument(identity, metadata)


def decision(
    symbol: str,
    *,
    direction: SignalDirection = SignalDirection.LONG,
    valid: bool = True,
    reason: str = "MISSING_OBSERVATION",
) -> StrategyDecision:
    instrument_id = InstrumentId(symbol)
    signal = (
        StrategySignal(
            strategy_id=STRATEGY,
            strategy_version="1.0.0",
            instrument_id=instrument_id,
            decision_ts_ns=DECISION,
            signal_direction=direction,
            valid=True,
            signal_value=None,
            source_feature_refs=("b" * 64,),
        )
        if valid
        else None
    )
    return StrategyDecision.create(
        strategy_id=STRATEGY,
        strategy_version="1.0.0",
        instrument_id=instrument_id,
        venue_id=VENUE,
        decision_ts_ns=DECISION,
        eligible_execution_ts_ns=EXECUTION,
        signal=signal,
        momentum_value=0.1
        if valid and direction is SignalDirection.LONG
        else (0.0 if valid else None),
        exact_sign=1 if valid and direction is SignalDirection.LONG else (0 if valid else None),
        validity_status=(
            FeatureValidityStatus.VALID if valid else FeatureValidityStatus.INVALID_INPUT
        ),
        validity_reason_code=None if valid else reason,
        validity_reason=None if valid else "Required feature was unavailable or invalid.",
        decision_reason="fixture",
        feature_result_id="b" * 64,
        dataset_id=DATASET,
        dataset_revision_id=REVISION,
        instrument_metadata_revision=f"metadata-{symbol}",
        universe_revision=UNIVERSE_REVISION,
        parameter_hash="c" * 64,
        configuration_hash=CONFIG_HASH,
        causation_event_id=f"event-{symbol}",
    )


def engine(policy: CompletenessPolicy = CompletenessPolicy.STRICT_ALL_ELIGIBLE):
    return MultiInstrumentProposalEngine(completeness_policy=policy)


def propose(
    universe,
    decisions,
    policy=CompletenessPolicy.STRICT_ALL_ELIGIBLE,
    *,
    instrument_failures=(),
):
    return engine(policy).propose(
        tuple(universe),
        tuple(decisions),
        instrument_failures=tuple(instrument_failures),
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


def test_one_invalid_instrument_does_not_invalidate_valid_long_instruments() -> None:
    outcome = propose(
        [member("BTCUSDT"), member("ETHUSDT"), member("SOLUSDT")],
        [
            decision("BTCUSDT"),
            decision("ETHUSDT", valid=False),
            decision("SOLUSDT", direction=SignalDirection.FLAT),
        ],
    )
    assert outcome.proposal is not None
    assert outcome.proposal.quote_currency == Currency("USDT")
    assert outcome.proposal.target_weights == outcome.proposal.weights
    assert outcome.proposal.instrument_decision_references == outcome.proposal.decision_refs
    assert outcome.proposal.excluded_instruments == outcome.proposal.exclusions
    assert outcome.proposal.eligible_instrument_count == 3
    assert outcome.proposal.invalid_instrument_count == 1
    assert outcome.proposal.completeness_policy is CompletenessPolicy.STRICT_ALL_ELIGIBLE
    assert outcome.proposal.completeness_status == "VALID_WITH_EXCLUSIONS"
    assert outcome.proposal.proposal_validity == "VALID"
    assert outcome.proposal.dataset_revisions == ((DATASET, REVISION),)
    assert len(outcome.proposal.feature_lineage_digest) == 64
    assert outcome.proposal.proposal_reason == "EQUAL_WEIGHT_VALID_LONG_ONLY"
    assert outcome.audit.valid_count == 2
    assert outcome.audit.invalid_count == 1
    assert outcome.audit.long_count == 1
    assert outcome.audit.flat_count == 1
    assert dict((str(key), value.value) for key, value in outcome.proposal.weights) == {
        "BTCUSDT": Decimal("1.000000000000"),
        "ETHUSDT": Decimal("0"),
        "SOLUSDT": Decimal("0"),
    }
    assert outcome.exclusions[0].instrument_id == InstrumentId("ETHUSDT")
    assert outcome.exclusions[0].reason_code == "MISSING_OBSERVATION"
    assert tuple(str(item[0]) for item in outcome.proposal.decision_refs) == (
        "BTCUSDT",
        "ETHUSDT",
        "SOLUSDT",
    )


def test_equal_weight_denominator_contains_only_valid_long_instruments() -> None:
    outcome = propose(
        [member("BTCUSDT"), member("ETHUSDT"), member("SOLUSDT"), member("BNBUSDT")],
        [
            decision("BTCUSDT"),
            decision("ETHUSDT", valid=False),
            decision("SOLUSDT"),
            decision("BNBUSDT", direction=SignalDirection.FLAT),
        ],
    )
    assert outcome.proposal is not None
    weights = dict((str(key), value.value) for key, value in outcome.proposal.weights)
    assert weights["BTCUSDT"] == Decimal("0.500000000000")
    assert weights["SOLUSDT"] == Decimal("0.500000000000")
    assert weights["ETHUSDT"] == 0
    assert weights["BNBUSDT"] == 0
    assert sum(weights.values()) == Decimal(1)


def test_third_equal_weight_is_rounded_down_without_residual_reassignment() -> None:
    outcome = propose(
        [member("BTCUSDT"), member("ETHUSDT"), member("SOLUSDT")],
        [decision("BTCUSDT"), decision("ETHUSDT"), decision("SOLUSDT")],
    )
    assert outcome.proposal is not None
    values = [weight.value for _, weight in outcome.proposal.weights]
    assert values == [Decimal("0.333333333333")] * 3
    assert sum(values) == Decimal("0.999999999999")


def test_all_invalid_instruments_produce_no_proposal() -> None:
    outcome = propose(
        [member("BTCUSDT"), member("ETHUSDT")],
        [decision("BTCUSDT", valid=False), decision("ETHUSDT", valid=False)],
    )
    assert outcome.proposal is None
    assert outcome.rejection_reason_code == "NO_VALID_LONG_INSTRUMENTS"
    assert outcome.audit.invalid_count == 2
    assert len(outcome.exclusions) == 2


def test_all_flat_instruments_produce_all_cash_proposal() -> None:
    outcome = propose(
        [member("BTCUSDT"), member("ETHUSDT")],
        [
            decision("BTCUSDT", direction=SignalDirection.FLAT),
            decision("ETHUSDT", direction=SignalDirection.FLAT),
        ],
    )
    assert outcome.proposal is not None
    assert outcome.proposal.proposal_reason == "ALL_CASH_NO_VALID_LONG"
    assert [weight.value for _, weight in outcome.proposal.weights] == [0, 0]
    assert outcome.audit.flat_count == 2


def test_missing_strategy_decision_is_an_instrument_level_failure() -> None:
    outcome = propose([member("BTCUSDT"), member("ETHUSDT")], [decision("BTCUSDT")])
    assert outcome.proposal is not None
    assert outcome.audit.invalid_count == 1
    assert outcome.exclusions[0].reason_code == "MISSING_STRATEGY_DECISION"
    assert dict((str(key), value.value) for key, value in outcome.proposal.weights)["ETHUSDT"] == 0


def test_unknown_historical_universe_evidence_fails_closed_in_strict_mode() -> None:
    outcome = propose(
        [member("BTCUSDT"), member("ETHUSDT", historical=False)],
        [decision("BTCUSDT")],
    )
    assert outcome.proposal is None
    assert outcome.rejection_reason_code == "UNIVERSE_COMPLETENESS_UNPROVEN"
    assert outcome.audit.eligible_count == 1
    assert outcome.audit.valid_count == 1
    assert outcome.audit.long_count == 1
    assert outcome.exclusions[0].reason_code == "HISTORICAL_ELIGIBILITY_EVIDENCE_UNAVAILABLE"


def test_valid_subset_explicitly_excludes_unknown_historical_member() -> None:
    outcome = propose(
        [member("BTCUSDT"), member("ETHUSDT", historical=False)],
        [decision("BTCUSDT")],
        policy=CompletenessPolicy.VALID_SUBSET,
    )
    assert outcome.proposal is not None
    assert outcome.audit.eligible_count == 1
    assert outcome.audit.excluded_count == 1
    assert outcome.exclusions[0].instrument_id == InstrumentId("ETHUSDT")


@pytest.mark.parametrize(
    ("status", "expected"),
    [
        (InstrumentStatus.HALTED, UniverseEligibility.SUSPENDED),
        (InstrumentStatus.DELISTED, UniverseEligibility.DELISTED),
        (InstrumentStatus.INACTIVE, UniverseEligibility.INACTIVE),
        (InstrumentStatus.UNKNOWN, UniverseEligibility.UNKNOWN_STATUS),
    ],
)
def test_historical_status_is_classified_without_inference(status, expected) -> None:
    eligibility, _ = classify_universe_member(
        member("BTCUSDT", status=status),
        decision_ts_ns=DECISION,
        snapshot_cutoff_ns=CUTOFF,
        quote_currency="USDT",
    )
    assert eligibility is expected


def test_not_yet_listed_and_delisted_are_point_in_time_classifications() -> None:
    not_listed = member("BTCUSDT", listing=TimestampNs(2_000))
    delisted = member("ETHUSDT", delisted=TimestampNs(999), valid_to=TimestampNs(999))
    assert (
        classify_universe_member(
            not_listed,
            decision_ts_ns=DECISION,
            snapshot_cutoff_ns=CUTOFF,
            quote_currency="USDT",
        )[0]
        is UniverseEligibility.NOT_YET_LISTED
    )
    assert (
        classify_universe_member(
            delisted,
            decision_ts_ns=DECISION,
            snapshot_cutoff_ns=CUTOFF,
            quote_currency="USDT",
        )[0]
        is UniverseEligibility.DELISTED
    )


def test_metadata_outside_point_in_time_cutoffs_is_unknown() -> None:
    future = member("BTCUSDT")
    future_metadata = InstrumentMetadataRecord(
        instrument_id=future.identity.instrument_id,
        valid_from_ns=TimestampNs(0),
        valid_to_ns=None,
        as_of_ingest_ns=TimestampNs(1_600),
        revision_id="metadata-future",
        status=InstrumentStatus.ACTIVE,
        source_id=SourceId("fixture"),
        constraints=InstrumentConstraints(),
        knowledge_ts_ns=TimestampNs(100),
        revision_seq=1,
        historical_evidence=True,
    )
    eligibility, reason = classify_universe_member(
        UniverseInstrument(future.identity, future_metadata),
        decision_ts_ns=DECISION,
        snapshot_cutoff_ns=CUTOFF,
        quote_currency="USDT",
    )
    assert eligibility is UniverseEligibility.UNKNOWN_STATUS
    assert reason == "METADATA_NOT_VISIBLE_AT_PIT_CUTOFF"


def test_quote_currency_mismatch_is_excluded() -> None:
    outcome = propose(
        [member("BTCUSDT"), member("ETHBTC", quote="BTC")],
        [decision("BTCUSDT")],
        policy=CompletenessPolicy.VALID_SUBSET,
    )
    assert outcome.proposal is not None
    assert outcome.exclusions[0].reason_code == "QUOTE_CURRENCY_MISMATCH"


def test_output_is_deterministic_under_input_permutation() -> None:
    universe = [member("BTCUSDT"), member("ETHUSDT"), member("SOLUSDT")]
    decisions = [
        decision("BTCUSDT"),
        decision("ETHUSDT", valid=False),
        decision("SOLUSDT"),
    ]
    left = propose(universe, decisions)
    right = propose(list(reversed(universe)), list(reversed(decisions)))
    assert left.proposal == right.proposal
    assert left.proposal is not None
    assert left.proposal.proposal_id == right.proposal.proposal_id


def test_duplicate_universe_and_decisions_are_rejected() -> None:
    with pytest.raises(ValueError, match="duplicate instrument IDs"):
        propose([member("BTCUSDT"), member("BTCUSDT")], [decision("BTCUSDT")])
    with pytest.raises(ValueError, match="multiple strategy decisions"):
        propose([member("BTCUSDT")], [decision("BTCUSDT"), decision("BTCUSDT")])


def test_decision_context_mismatch_isolated_as_invalid_instrument() -> None:
    mismatched = StrategyDecision.create(
        strategy_id=STRATEGY,
        strategy_version="1.0.0",
        instrument_id=InstrumentId("ETHUSDT"),
        venue_id=VENUE,
        decision_ts_ns=TimestampNs(999),
        eligible_execution_ts_ns=EXECUTION,
        signal=StrategySignal(
            strategy_id=STRATEGY,
            strategy_version="1.0.0",
            instrument_id=InstrumentId("ETHUSDT"),
            decision_ts_ns=TimestampNs(999),
            signal_direction=SignalDirection.LONG,
            valid=True,
            signal_value=None,
            source_feature_refs=("b" * 64,),
        ),
        momentum_value=0.1,
        exact_sign=1,
        validity_status=FeatureValidityStatus.VALID,
        validity_reason_code=None,
        validity_reason=None,
        decision_reason="fixture",
        feature_result_id="b" * 64,
        dataset_id=DATASET,
        dataset_revision_id=REVISION,
        instrument_metadata_revision="metadata-ETHUSDT",
        universe_revision=UNIVERSE_REVISION,
        parameter_hash="c" * 64,
        configuration_hash=CONFIG_HASH,
        causation_event_id="event-ETHUSDT",
    )
    outcome = propose(
        [member("BTCUSDT"), member("ETHUSDT")],
        [decision("BTCUSDT"), mismatched],
    )
    assert outcome.proposal is not None
    assert outcome.audit.invalid_count == 1
    assert any(item.reason_code == "DECISION_CONTEXT_MISMATCH" for item in outcome.exclusions)


def test_closed_metadata_validity_interval_is_not_treated_as_active() -> None:
    original = member("BTCUSDT")
    closed_metadata = InstrumentMetadataRecord(
        instrument_id=original.identity.instrument_id,
        valid_from_ns=TimestampNs(0),
        valid_to_ns=TimestampNs(999),
        as_of_ingest_ns=TimestampNs(100),
        revision_id="metadata-closed",
        status=InstrumentStatus.ACTIVE,
        source_id=SourceId("fixture"),
        constraints=InstrumentConstraints(),
        knowledge_ts_ns=TimestampNs(100),
        revision_seq=2,
        historical_evidence=True,
    )
    eligibility, reason = classify_universe_member(
        UniverseInstrument(original.identity, closed_metadata),
        decision_ts_ns=DECISION,
        snapshot_cutoff_ns=CUTOFF,
        quote_currency="USDT",
    )
    assert eligibility is UniverseEligibility.UNKNOWN_STATUS
    assert reason == "METADATA_VALIDITY_INTERVAL_CLOSED"


def test_universe_resolution_uses_stage3_point_in_time_lookup() -> None:
    class Registry:
        def __init__(self) -> None:
            self.calls = []

        def lookup(self, instrument_id, *, valid_at_ns, decision_ts_ns, snapshot_cutoff_ns):
            self.calls.append((instrument_id, valid_at_ns, decision_ts_ns, snapshot_cutoff_ns))
            return member(str(instrument_id)).metadata

    registry = Registry()
    identities = (member("ETHUSDT").identity, member("BTCUSDT").identity)
    resolved = resolve_universe(
        identities,
        registry,
        decision_ts_ns=DECISION,
        snapshot_cutoff_ns=CUTOFF,
    )
    assert tuple(str(item.identity.instrument_id) for item in resolved) == (
        "BTCUSDT",
        "ETHUSDT",
    )
    assert len(registry.calls) == 2
    assert all(call[1:] == (DECISION, DECISION, CUTOFF) for call in registry.calls)


def test_strategy_evaluation_failure_isolated_per_instrument() -> None:
    class Registry:
        def __init__(self) -> None:
            self.evaluated = []

        def get(self, strategy_id, strategy_version):
            return SimpleNamespace(parameter_hash="c" * 64)

        def evaluate(self, context):
            self.evaluated.append(context.instrument_id)
            if context.instrument_id == InstrumentId("BTCUSDT"):
                raise StrategyInputError("required feature is missing")
            return decision("ETHUSDT")

    def context(symbol: str):
        return SimpleNamespace(
            strategy_id=STRATEGY,
            strategy_version="1.0.0",
            instrument_id=InstrumentId(symbol),
            venue_id=VENUE,
            decision_ts_ns=DECISION,
            eligible_execution_ts_ns=EXECUTION,
            dataset_id=DATASET,
            dataset_revision_id=REVISION,
            configuration_hash=CONFIG_HASH,
            instrument_metadata_revision=f"metadata-{symbol}",
            universe_revision=UNIVERSE_REVISION,
            causation_event_id=f"event-{symbol}",
            feature_results=(SimpleNamespace(feature_result_id="e" * 64),),
        )

    registry = Registry()
    results = MultiInstrumentStrategyEngine(registry).evaluate(
        (context("ETHUSDT"), context("BTCUSDT"))
    )
    assert tuple(str(item.instrument_id) for item in results.decisions) == ("ETHUSDT",)
    assert len(results.failures) == 1
    assert results.failures[0].instrument_id == InstrumentId("BTCUSDT")
    assert results.failures[0].reason_code == "STRATEGY_INPUT_INVALID"
    assert results.failures[0].feature_result_refs == ("e" * 64,)
    assert registry.evaluated == [InstrumentId("BTCUSDT"), InstrumentId("ETHUSDT")]

    outcome = propose(
        [member("BTCUSDT"), member("ETHUSDT")],
        results.decisions,
        instrument_failures=results.failures,
    )
    assert outcome.proposal is not None
    assert outcome.audit.invalid_count == 1
    assert outcome.audit.long_count == 1
    assert outcome.exclusions[0].instrument_id == InstrumentId("BTCUSDT")
    assert outcome.exclusions[0].feature_result_refs == ("e" * 64,)
    assert len(outcome.proposal.feature_lineage_digest) == 64


def test_strategy_evaluation_requires_completed_stage4_barrier() -> None:
    class Registry:
        def get(self, strategy_id, strategy_version):
            return SimpleNamespace(parameter_hash="c" * 64)

        def evaluate(self, context):
            return decision(str(context.instrument_id))

    contexts = (
        SimpleNamespace(
            strategy_id=STRATEGY,
            strategy_version="1.0.0",
            instrument_id=InstrumentId("BTCUSDT"),
            venue_id=VENUE,
            decision_ts_ns=DECISION,
            eligible_execution_ts_ns=EXECUTION,
            dataset_id=DATASET,
            dataset_revision_id=REVISION,
            configuration_hash=CONFIG_HASH,
            instrument_metadata_revision="metadata-BTCUSDT",
            universe_revision=UNIVERSE_REVISION,
            causation_event_id="event-BTCUSDT",
        ),
    )
    strategy_engine = MultiInstrumentStrategyEngine(Registry())
    with pytest.raises(ValueError, match="completed scheduler barrier"):
        strategy_engine.evaluate_after_barrier(
            SimulationBarrier("daily-1", DECISION),
            contexts,
        )
    completed = SimulationBarrier(
        "daily-1", DECISION, BarrierStatus.COMPLETED, processed_event_count=1
    )
    results = strategy_engine.evaluate_after_barrier(completed, contexts)
    assert len(results.decisions) == 1


def test_strategy_evaluation_rejects_mixed_strategy_boundaries() -> None:
    class Registry:
        def get(self, strategy_id, strategy_version):
            return SimpleNamespace(parameter_hash="c" * 64)

        def evaluate(self, context):
            return decision(str(context.instrument_id))

    base = SimpleNamespace(
        strategy_id=STRATEGY,
        strategy_version="1.0.0",
        instrument_id=InstrumentId("BTCUSDT"),
        venue_id=VENUE,
        decision_ts_ns=DECISION,
        eligible_execution_ts_ns=EXECUTION,
        dataset_id=DATASET,
        dataset_revision_id=REVISION,
        configuration_hash=CONFIG_HASH,
        instrument_metadata_revision="metadata-BTCUSDT",
        universe_revision=UNIVERSE_REVISION,
        causation_event_id="event-BTCUSDT",
    )
    changed = SimpleNamespace(
        **{
            **base.__dict__,
            "decision_ts_ns": TimestampNs(999),
            "instrument_id": InstrumentId("ETHUSDT"),
        }
    )
    with pytest.raises(ValueError, match="share strategy and decision boundary"):
        MultiInstrumentStrategyEngine(Registry()).evaluate((base, changed))


def test_initial_universe_rejects_non_binance_spot_identity() -> None:
    identity = InstrumentIdentity(
        instrument_id=InstrumentId("BTCUSDT"),
        venue_id=VenueId("other_venue"),
        canonical_symbol="BTC/USDT",
        base_currency=Currency("BTC"),
        quote_currency=Currency("USDT"),
        venue_symbol="BTCUSDT",
    )
    with pytest.raises(ValueError, match="Binance Spot"):
        UniverseInstrument(identity, None)


def valid_proposal() -> TargetPortfolioProposal:
    outcome = propose(
        [member("BTCUSDT"), member("ETHUSDT")],
        [
            decision("BTCUSDT"),
            decision("ETHUSDT", direction=SignalDirection.FLAT),
        ],
    )
    assert outcome.proposal is not None
    return outcome.proposal


def proposal_with_exclusions() -> TargetPortfolioProposal:
    outcome = propose(
        [member("BTCUSDT"), member("ETHUSDT"), member("SOLUSDT")],
        [
            decision("BTCUSDT"),
            decision("ETHUSDT", valid=False),
            decision("SOLUSDT", valid=False),
        ],
    )
    assert outcome.proposal is not None
    return outcome.proposal


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        ({"eligible_execution_ts_ns": TimestampNs(0)}, "cannot precede decision time"),
        ({"quote_currency": Currency("BTC")}, "USDT-denominated"),
        ({"strategy_version": ""}, "revisions must be nonempty"),
        ({"universe_revision": ""}, "revisions must be nonempty"),
        ({"completeness_status": "UNKNOWN"}, "unsupported proposal completeness"),
        ({"proposal_validity": "INVALID"}, "constructed target proposal must be valid"),
        ({"proposal_reason": ""}, "proposal reason must be nonempty"),
        ({"weights": ()}, "one target entry per configured instrument"),
        ({"configuration_hash": "bad"}, "configuration_hash must be lowercase SHA-256"),
        ({"feature_lineage_digest": "bad"}, "feature_lineage_digest must be lowercase SHA-256"),
        ({"proposal_id": "bad"}, "proposal_id must be lowercase SHA-256"),
        ({"proposal_id": "0" * 64}, "proposal content digest mismatch"),
        ({"dataset_revisions": ()}, "dataset revision manifest is inconsistent"),
    ],
)
def test_target_proposal_rejects_invalid_contract_metadata(changes, message) -> None:
    with pytest.raises(ValueError, match=message):
        replace(valid_proposal(), **changes)


def test_target_proposal_rejects_weight_count_order_and_value_errors() -> None:
    base = valid_proposal()
    with pytest.raises(ValueError, match="match configured instrument count"):
        replace(base, weights=base.weights[:1])
    with pytest.raises(ValueError, match="canonically ordered"):
        replace(base, weights=tuple(reversed(base.weights)))
    with pytest.raises(ValueError, match="unique and canonically ordered"):
        replace(base, weights=(base.weights[0], base.weights[0]))
    with pytest.raises(ValueError, match="nonnegative"):
        replace(
            base,
            weights=(
                (base.weights[0][0], PortfolioWeight(Decimal("-0.1"))),
                base.weights[1],
            ),
        )
    with pytest.raises(ValueError, match="all-cash proposal requires"):
        replace(
            base,
            weights=tuple(
                (instrument_id, PortfolioWeight(Decimal(0))) for instrument_id, _ in base.weights
            ),
        )
    with pytest.raises(ValueError, match="cannot exceed one"):
        replace(
            base,
            weights=tuple(
                (instrument_id, PortfolioWeight(Decimal("0.6")))
                for instrument_id, _ in base.weights
            ),
        )


def test_target_proposal_rejects_decision_reference_errors() -> None:
    base = valid_proposal()
    with pytest.raises(ValueError, match="canonically ordered"):
        replace(base, decision_refs=tuple(reversed(base.decision_refs)))
    with pytest.raises(ValueError, match="must be unique"):
        replace(base, decision_refs=(base.decision_refs[0], base.decision_refs[0]))
    with pytest.raises(ValueError, match="configured instruments"):
        replace(
            base,
            decision_refs=((InstrumentId("DOGEUSDT"), "a" * 64, "b" * 64),),
        )
    with pytest.raises(ValueError, match="SHA-256 identities"):
        replace(
            base,
            decision_refs=((base.decision_refs[0][0], "bad", "b" * 64),),
        )


def test_target_proposal_rejects_exclusion_and_audit_mismatches() -> None:
    base = proposal_with_exclusions()
    with pytest.raises(ValueError, match="canonically ordered"):
        replace(base, exclusions=tuple(reversed(base.exclusions)))
    with pytest.raises(ValueError, match="must be unique"):
        replace(base, exclusions=(base.exclusions[0], base.exclusions[0]))
    invalid_audit = replace(
        base.audit,
        valid_count=1,
        invalid_count=1,
        long_count=1,
        flat_count=0,
        excluded_count=2,
    )
    with pytest.raises(ValueError, match="every eligible instrument"):
        replace(base, audit=invalid_audit)
    with pytest.raises(ValueError, match="excluded count must match"):
        replace(base, exclusions=base.exclusions[:1])


def test_target_proposal_rejects_lineage_digest_mismatch() -> None:
    base = valid_proposal()
    with pytest.raises(ValueError, match="proposal content digest mismatch"):
        replace(base, feature_lineage_digest="f" * 64)


@pytest.mark.parametrize(
    ("values", "message"),
    [
        ((-1, 0, 0, 0, 0, 0, 0), "counts must be nonnegative"),
        ((1, 1, 1, 1, 1, 1, 0), "cannot exceed eligible count"),
        ((1, 1, 1, 0, 0, 0, 0), "partition into LONG and FLAT"),
    ],
)
def test_allocation_audit_rejects_inconsistent_counts(values, message) -> None:
    with pytest.raises(ValueError, match=message):
        AllocationAudit(*values)


def test_instrument_exclusion_validates_reason_and_feature_lineage() -> None:
    with pytest.raises(ValueError, match="requires a reason"):
        InstrumentExclusion(InstrumentId("BTCUSDT"), "", "reason")
    with pytest.raises(ValueError, match="requires a reason"):
        InstrumentExclusion(InstrumentId("BTCUSDT"), "CODE", "")
    with pytest.raises(ValueError, match="unique and canonically ordered"):
        InstrumentExclusion(InstrumentId("BTCUSDT"), "CODE", "reason", ("b" * 64, "a" * 64))
    with pytest.raises(ValueError, match="unique and canonically ordered"):
        InstrumentExclusion(InstrumentId("BTCUSDT"), "CODE", "reason", ("a" * 64, "a" * 64))
    with pytest.raises(ValueError, match="lowercase SHA-256"):
        InstrumentExclusion(InstrumentId("BTCUSDT"), "CODE", "reason", ("bad",))


def test_multi_instrument_evaluation_rejects_duplicate_or_overlapping_results() -> None:
    btc = decision("BTCUSDT")
    eth_failure = InstrumentExclusion(InstrumentId("ETHUSDT"), "BAD", "invalid")
    ada_failure = InstrumentExclusion(InstrumentId("ADAUSDT"), "BAD", "invalid")
    with pytest.raises(ValueError, match="canonically ordered"):
        MultiInstrumentEvaluation((btc,), (eth_failure, ada_failure))
    with pytest.raises(ValueError, match="decisions must be unique"):
        MultiInstrumentEvaluation((btc, btc), ())
    with pytest.raises(ValueError, match="failures must be unique"):
        MultiInstrumentEvaluation((), (eth_failure, eth_failure))
    with pytest.raises(ValueError, match="both a decision and an evaluation failure"):
        MultiInstrumentEvaluation(
            (btc,), (InstrumentExclusion(InstrumentId("BTCUSDT"), "BAD", "invalid"),)
        )


def test_universe_instrument_rejects_metadata_identity_mismatch() -> None:
    btc = member("BTCUSDT")
    eth = member("ETHUSDT")
    with pytest.raises(ValueError, match="instrument IDs differ"):
        UniverseInstrument(eth.identity, btc.metadata)


def test_resolve_universe_rejects_duplicate_instrument_ids() -> None:
    identity = member("BTCUSDT").identity

    class Registry:
        def lookup(self, instrument_id, *, valid_at_ns, decision_ts_ns, snapshot_cutoff_ns):
            return member(str(instrument_id)).metadata

    with pytest.raises(ValueError, match="duplicate instrument IDs"):
        resolve_universe(
            (identity, identity),
            Registry(),
            decision_ts_ns=DECISION,
            snapshot_cutoff_ns=CUTOFF,
        )


def test_proposal_outcome_rejects_inconsistent_proposal_presence() -> None:
    base = valid_proposal()
    with pytest.raises(ValueError, match="requires an explicit rejection reason"):
        ProposalOutcome(None, base.audit, (), None)
    with pytest.raises(ValueError, match="cannot carry a rejection reason"):
        ProposalOutcome(base, base.audit, (), "REJECTED")


def test_proposal_engine_rejects_invalid_global_context_and_decision_membership() -> None:
    with pytest.raises(ValueError, match="restricted to USDT"):
        MultiInstrumentProposalEngine(quote_currency="BTC")
    proposal_engine = MultiInstrumentProposalEngine()
    with pytest.raises(ValueError, match="first UTC daily open"):
        proposal_engine.propose(
            (member("BTCUSDT"),),
            (decision("BTCUSDT"),),
            strategy_id=str(STRATEGY),
            strategy_version="1.0.0",
            decision_ts_ns=DECISION,
            snapshot_cutoff_ns=CUTOFF,
            eligible_execution_ts_ns=TimestampNs(2_000),
            dataset_id=str(DATASET),
            dataset_revision_id=str(REVISION),
            configuration_hash=CONFIG_HASH,
            universe_revision=UNIVERSE_REVISION,
        )
    with pytest.raises(ValueError, match="outside the configured universe"):
        propose([member("BTCUSDT")], [decision("ETHUSDT")])
    with pytest.raises(ValueError, match="multiple strategy decisions"):
        propose([member("BTCUSDT")], [decision("BTCUSDT"), decision("BTCUSDT")])


def test_proposal_engine_rejects_invalid_failure_membership_and_overlap() -> None:
    failure = InstrumentExclusion(InstrumentId("ETHUSDT"), "BAD", "invalid")
    with pytest.raises(ValueError, match="multiple strategy failures"):
        propose(
            [member("BTCUSDT"), member("ETHUSDT")],
            [],
            instrument_failures=(failure, failure),
        )
    with pytest.raises(ValueError, match="strategy failure is outside"):
        propose([member("BTCUSDT")], [], instrument_failures=(failure,))
    with pytest.raises(ValueError, match="both a decision and an evaluation failure"):
        propose(
            [member("BTCUSDT")],
            [decision("BTCUSDT")],
            instrument_failures=(InstrumentExclusion(InstrumentId("BTCUSDT"), "BAD", "invalid"),),
        )


def test_empty_universe_and_empty_strategy_batch_are_handled_explicitly() -> None:
    empty = propose([], [])
    assert empty.proposal is None
    assert empty.rejection_reason_code == "EMPTY_UNIVERSE"
    result = MultiInstrumentStrategyEngine(SimpleNamespace()).evaluate(())
    assert result.decisions == ()
    assert result.failures == ()


def test_strategy_decision_for_unknown_universe_member_is_rejected() -> None:
    with pytest.raises(ValueError, match="universe-ineligible"):
        propose(
            [member("BTCUSDT"), member("ETHUSDT", historical=False)],
            [decision("BTCUSDT"), decision("ETHUSDT")],
            policy=CompletenessPolicy.VALID_SUBSET,
        )


def test_future_metadata_revision_cannot_change_historical_proposal() -> None:
    original_btc = member("BTCUSDT")
    original_eth = member("ETHUSDT")
    assert original_btc.metadata is not None
    future_btc = replace(
        original_btc.metadata,
        status=InstrumentStatus.DELISTED,
        as_of_ingest_ns=TimestampNs(2_000),
        knowledge_ts_ns=TimestampNs(2_000),
        revision_id="metadata-BTCUSDT-future",
        revision_seq=2,
        delisted_at_ns=TimestampNs(1_900),
    )

    class VersionedRegistry:
        def __init__(self, include_future: bool) -> None:
            self.records = {
                original_btc.identity.instrument_id: (
                    (original_btc.metadata, future_btc)
                    if include_future
                    else (original_btc.metadata,)
                ),
                original_eth.identity.instrument_id: (original_eth.metadata,),
            }

        def lookup(
            self,
            instrument_id,
            *,
            valid_at_ns,
            decision_ts_ns,
            snapshot_cutoff_ns,
        ):
            eligible = tuple(
                record
                for record in self.records[instrument_id]
                if record.valid_from_ns.value <= valid_at_ns.value
                and record.knowledge_ts_ns is not None
                and record.knowledge_ts_ns.value <= decision_ts_ns.value
                and record.as_of_ingest_ns.value <= snapshot_cutoff_ns.value
            )
            return max(eligible, key=lambda record: record.revision_seq) if eligible else None

    identities = (original_btc.identity, original_eth.identity)
    baseline = resolve_universe(
        identities,
        VersionedRegistry(include_future=False),
        decision_ts_ns=DECISION,
        snapshot_cutoff_ns=CUTOFF,
    )
    perturbed = resolve_universe(
        identities,
        VersionedRegistry(include_future=True),
        decision_ts_ns=DECISION,
        snapshot_cutoff_ns=CUTOFF,
    )
    assert baseline == perturbed
    baseline_outcome = propose(
        baseline,
        [decision("BTCUSDT"), decision("ETHUSDT")],
    )
    perturbed_outcome = propose(
        perturbed,
        [decision("BTCUSDT"), decision("ETHUSDT")],
    )
    assert baseline_outcome.proposal is not None
    assert perturbed_outcome.proposal is not None
    assert baseline_outcome.proposal.proposal_id == perturbed_outcome.proposal.proposal_id


def test_target_proposal_is_immutable_and_content_digest_detects_tampering() -> None:
    outcome = propose([member("BTCUSDT")], [decision("BTCUSDT")])
    assert outcome.proposal is not None
    with pytest.raises(AttributeError):
        outcome.proposal.proposal_reason = "mutated"
    with pytest.raises(ValueError, match="content digest mismatch"):
        replace(outcome.proposal, decision_ts_ns=TimestampNs(999))


def test_known_ineligible_universe_returns_no_eligible_instruments() -> None:
    outcome = propose(
        [member("BTCUSDT", status=InstrumentStatus.DELISTED)],
        [],
    )
    assert outcome.proposal is None
    assert outcome.rejection_reason_code == "NO_ELIGIBLE_INSTRUMENTS"
    assert outcome.audit.eligible_count == 0
    assert outcome.audit.excluded_count == 1


def test_retracted_metadata_revision_cannot_establish_universe_eligibility() -> None:
    original = member("BTCUSDT")
    assert original.metadata is not None
    retracted = replace(original.metadata, retracted=True)
    eligibility, reason = classify_universe_member(
        UniverseInstrument(original.identity, retracted),
        decision_ts_ns=DECISION,
        snapshot_cutoff_ns=CUTOFF,
        quote_currency="USDT",
    )
    assert eligibility is UniverseEligibility.UNKNOWN_STATUS
    assert reason == "METADATA_REVISION_RETRACTED"
