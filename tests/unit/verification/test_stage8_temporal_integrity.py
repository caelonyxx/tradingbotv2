"""Stage 8.2 temporal audits and look-ahead invariance tests."""

from __future__ import annotations

from decimal import Decimal

import pytest

from momentum_research_lab.data.storage.pit import PITCandidate
from momentum_research_lab.domain.enums import (
    AvailabilityBasis,
    EventType,
    MarketDataInterval,
    OrderSide,
    OrderType,
    SignalDirection,
)
from momentum_research_lab.domain.events import EventEnvelope
from momentum_research_lab.domain.identifiers import (
    DatasetId,
    DatasetRevisionId,
    EventId,
    FillId,
    InstrumentId,
    OrderId,
    RunId,
    SourceId,
    StrategyId,
    VenueId,
)
from momentum_research_lab.domain.market_data import DailyBar
from momentum_research_lab.domain.orders import Fill, OrderIntent
from momentum_research_lab.domain.primitives import Currency, Price, Quantity, TimestampNs
from momentum_research_lab.domain.signals import StrategySignal
from momentum_research_lab.features.catalog import register_initial_feature_library
from momentum_research_lab.features.execution_context import FeatureContext, FeatureObservation
from momentum_research_lab.features.identifiers import FeatureId
from momentum_research_lab.features.metadata import FeatureValueType
from momentum_research_lab.features.orchestration import FeatureBatch, FeatureOrchestrator
from momentum_research_lab.features.registry import FeatureRegistry
from momentum_research_lab.features.results import FeatureResult
from momentum_research_lab.features.validity import FeatureValidity, FeatureValidityStatus
from momentum_research_lab.strategies.results import StrategyDecision
from momentum_research_lab.verification.temporal import (
    TemporalAuditStatus,
    TemporalFindingCode,
    TemporalIntegrityAuditor,
)

DAY_NS = 86_400_000_000_000
INSTRUMENT = InstrumentId("BTCUSDT")
VENUE = VenueId("binance_spot")
SOURCE = SourceId("binance")
STRATEGY = StrategyId("momentum-28d")
USDT = Currency("USDT")


def make_bar(
    *,
    basis: AvailabilityBasis = AvailabilityBasis.SOURCE,
    bar_end: int = DAY_NS,
    available: int = DAY_NS + 10,
) -> DailyBar:
    published = TimestampNs(available) if basis is AvailabilityBasis.SOURCE else None
    model_id = "source-delay-v1" if basis is AvailabilityBasis.MODELED else None
    parameters = (("delay_ns", "10"),) if basis is AvailabilityBasis.MODELED else ()
    return DailyBar(
        INSTRUMENT,
        VENUE,
        MarketDataInterval.ONE_DAY,
        TimestampNs(bar_end - DAY_NS),
        TimestampNs(bar_end),
        TimestampNs(available),
        Price(Decimal("100")),
        Price(Decimal("102")),
        Price(Decimal("98")),
        Price(Decimal("100")),
        Quantity(Decimal("10")),
        SOURCE,
        "canonical-bar-revision-1",
        quote_volume=Decimal("1000"),
        source_published_at_ns=published,
        availability_basis=basis,
        availability_model_id=model_id,
        availability_model_parameters=parameters,
    )


def make_feature_result(
    *,
    observation: int = DAY_NS,
    available: int = DAY_NS + 10,
    computed: int = DAY_NS + 15,
) -> FeatureResult:
    return FeatureResult.create(
        feature_id=FeatureId("price.simple_return.1d"),
        feature_version="1.0.0",
        instrument_id=INSTRUMENT,
        venue_id=VENUE,
        interval=MarketDataInterval.ONE_DAY,
        observation_ts_ns=TimestampNs(observation),
        available_at_ns=TimestampNs(available),
        computed_at_ns=TimestampNs(computed),
        value=0.01,
        value_type=FeatureValueType.NUMERIC,
        unit="return",
        validity=FeatureValidity(FeatureValidityStatus.VALID),
        parameter_hash="a" * 64,
        configuration_hash="b" * 64,
        numerical_policy_version="float64-v1",
        implementation_version="1.0.0",
        dataset_id=DatasetId("stage8-temporal"),
        dataset_revision_id=DatasetRevisionId("revision-1"),
        lineage_digest="c" * 64,
        input_count=1,
        warmup_required=1,
        warmup_observed=1,
        exact_sign=1,
    )


def make_pit_candidate(
    *,
    knowledge: int | None = DAY_NS + 5,
    as_of_ingest: int = DAY_NS + 10,
    valid_from: int = 0,
    valid_to: int | None = None,
) -> PITCandidate[DailyBar]:
    return PITCandidate(
        make_bar(),
        INSTRUMENT,
        SOURCE,
        TimestampNs(valid_from),
        None if valid_to is None else TimestampNs(valid_to),
        None if knowledge is None else TimestampNs(knowledge),
        TimestampNs(as_of_ingest),
        1,
        record_type="BAR",
    )


def make_event(
    *, available: int | None = DAY_NS + 10, barrier: int | None = DAY_NS + 15
) -> EventEnvelope:
    return EventEnvelope(
        EventId("stage8-event-1"),
        EventType.BAR_AVAILABLE,
        SOURCE,
        TimestampNs(max(available or 0, barrier or 0, 120)),
        3,
        {"record": "bar"},
        available_at_ns=None if available is None else TimestampNs(available),
        barrier_ts_ns=None if barrier is None else TimestampNs(barrier),
    )


def make_strategy_decision(decision: int, eligible: int) -> StrategyDecision:
    signal = StrategySignal(
        STRATEGY,
        "1.0.0",
        INSTRUMENT,
        TimestampNs(decision),
        SignalDirection.LONG,
        True,
        Decimal("0.1"),
        ("d" * 64,),
    )
    return StrategyDecision.create(
        strategy_id=STRATEGY,
        strategy_version="1.0.0",
        instrument_id=INSTRUMENT,
        venue_id=VENUE,
        decision_ts_ns=TimestampNs(decision),
        eligible_execution_ts_ns=TimestampNs(eligible),
        signal=signal,
        momentum_value=0.1,
        exact_sign=1,
        validity_status=FeatureValidityStatus.VALID,
        validity_reason_code=None,
        validity_reason=None,
        decision_reason="positive exact momentum",
        feature_result_id="d" * 64,
        dataset_id=DatasetId("stage8-temporal"),
        dataset_revision_id=DatasetRevisionId("revision-1"),
        instrument_metadata_revision="metadata-v1",
        universe_revision="universe-v1",
        parameter_hash="e" * 64,
        configuration_hash="f" * 64,
        causation_event_id="stage8-event-1",
    )


def make_order_intent(
    *, decision: int = DAY_NS + 100, eligible: int | None = 2 * DAY_NS
) -> OrderIntent:
    return OrderIntent(
        OrderId("stage8-order-1"),
        INSTRUMENT,
        OrderSide.BUY,
        OrderType.MARKET,
        Quantity(Decimal("1")),
        TimestampNs(decision),
        STRATEGY,
        RunId("stage8-temporal-run"),
        eligible_execution_timestamp_ns=(None if eligible is None else TimestampNs(eligible)),
    )


def make_fill(*, execution: int, order_id: OrderId | None = None) -> Fill:
    return Fill(
        FillId(f"stage8-fill-{execution}"),
        order_id or OrderId("stage8-order-1"),
        INSTRUMENT,
        OrderSide.BUY,
        Quantity(Decimal("1")),
        Price(Decimal("100")),
        Decimal("0"),
        USDT,
        TimestampNs(execution),
    )


def test_feature_result_audit_checks_observation_availability_and_computation() -> None:
    auditor = TemporalIntegrityAuditor()
    valid = auditor.audit_feature_result(
        make_feature_result(), decision_ts_ns=TimestampNs(DAY_NS + 20)
    )
    assert valid.status is TemporalAuditStatus.PASS

    future_observation = auditor.audit_feature_result(
        make_feature_result(observation=DAY_NS + 30, available=DAY_NS + 35, computed=DAY_NS + 40),
        decision_ts_ns=TimestampNs(DAY_NS + 20),
    )
    assert future_observation.status is TemporalAuditStatus.FAIL
    assert {item.code for item in future_observation.findings} == {
        TemporalFindingCode.OBSERVATION_AFTER_DECISION,
        TemporalFindingCode.AVAILABILITY_AFTER_DECISION,
        TemporalFindingCode.COMPUTATION_AFTER_DECISION,
    }

    future_computation = auditor.audit_feature_result(
        make_feature_result(computed=DAY_NS + 30), decision_ts_ns=TimestampNs(DAY_NS + 20)
    )
    assert future_computation.status is TemporalAuditStatus.FAIL
    assert future_computation.findings[0].code is TemporalFindingCode.COMPUTATION_AFTER_DECISION


def test_daily_bar_audit_distinguishes_source_modeled_and_unknown_availability() -> None:
    auditor = TemporalIntegrityAuditor()
    assert (
        auditor.audit_daily_bar(
            make_bar(basis=AvailabilityBasis.SOURCE), decision_ts_ns=TimestampNs(DAY_NS + 20)
        ).status
        is TemporalAuditStatus.PASS
    )
    assert (
        auditor.audit_daily_bar(
            make_bar(basis=AvailabilityBasis.MODELED), decision_ts_ns=TimestampNs(DAY_NS + 20)
        ).status
        is TemporalAuditStatus.PASS
    )

    unknown = auditor.audit_daily_bar(
        make_bar(basis=AvailabilityBasis.UNKNOWN), decision_ts_ns=TimestampNs(DAY_NS + 20)
    )
    assert unknown.status is TemporalAuditStatus.INDETERMINATE
    assert unknown.findings[0].code is TemporalFindingCode.UNKNOWN_AVAILABILITY_BASIS

    future = auditor.audit_daily_bar(
        make_bar(basis=AvailabilityBasis.SOURCE, bar_end=DAY_NS + 30, available=DAY_NS + 40),
        decision_ts_ns=TimestampNs(DAY_NS + 20),
    )
    assert future.status is TemporalAuditStatus.FAIL
    assert {item.code for item in future.findings} == {
        TemporalFindingCode.OBSERVATION_AFTER_DECISION,
        TemporalFindingCode.AVAILABILITY_AFTER_DECISION,
        TemporalFindingCode.FUTURE_SOURCE_PUBLICATION,
    }


def test_pit_candidate_audit_checks_validity_knowledge_and_snapshot_cutoff() -> None:
    auditor = TemporalIntegrityAuditor()
    assert (
        auditor.audit_pit_candidate(
            make_pit_candidate(),
            decision_ts_ns=TimestampNs(DAY_NS + 20),
            snapshot_cutoff_ns=TimestampNs(DAY_NS + 20),
        ).status
        is TemporalAuditStatus.PASS
    )

    future_knowledge = auditor.audit_pit_candidate(
        make_pit_candidate(knowledge=DAY_NS + 30),
        decision_ts_ns=TimestampNs(DAY_NS + 20),
        snapshot_cutoff_ns=TimestampNs(DAY_NS + 20),
    )
    assert future_knowledge.status is TemporalAuditStatus.FAIL
    assert future_knowledge.findings[0].code is TemporalFindingCode.KNOWLEDGE_AFTER_DECISION

    late_ingestion = auditor.audit_pit_candidate(
        make_pit_candidate(as_of_ingest=DAY_NS + 30),
        decision_ts_ns=TimestampNs(DAY_NS + 20),
        snapshot_cutoff_ns=TimestampNs(DAY_NS + 20),
    )
    assert late_ingestion.status is TemporalAuditStatus.FAIL
    assert late_ingestion.findings[0].code is TemporalFindingCode.INGESTION_AFTER_SNAPSHOT

    unknown = auditor.audit_pit_candidate(
        make_pit_candidate(knowledge=None),
        decision_ts_ns=TimestampNs(DAY_NS + 20),
        snapshot_cutoff_ns=TimestampNs(DAY_NS + 20),
    )
    assert unknown.status is TemporalAuditStatus.INDETERMINATE
    assert unknown.findings[0].code is TemporalFindingCode.UNKNOWN_KNOWLEDGE_TIME

    invalid_interval = auditor.audit_pit_candidate(
        make_pit_candidate(valid_from=DAY_NS + 30),
        decision_ts_ns=TimestampNs(DAY_NS + 20),
        snapshot_cutoff_ns=TimestampNs(DAY_NS + 20),
    )
    assert invalid_interval.status is TemporalAuditStatus.FAIL
    assert invalid_interval.findings[0].code is TemporalFindingCode.RECORD_NOT_VALID_AT_DECISION


def test_event_audit_checks_logical_availability_and_scheduler_barrier() -> None:
    auditor = TemporalIntegrityAuditor()
    assert (
        auditor.audit_event(make_event(), decision_ts_ns=TimestampNs(DAY_NS + 20)).status
        is TemporalAuditStatus.PASS
    )

    future = auditor.audit_event(
        make_event(available=DAY_NS + 30, barrier=DAY_NS + 35),
        decision_ts_ns=TimestampNs(DAY_NS + 20),
    )
    assert future.status is TemporalAuditStatus.FAIL
    assert {item.code for item in future.findings} == {
        TemporalFindingCode.AVAILABILITY_AFTER_DECISION,
        TemporalFindingCode.EVENT_BARRIER_AFTER_DECISION,
    }

    unknown = auditor.audit_event(
        make_event(available=None, barrier=None), decision_ts_ns=TimestampNs(DAY_NS + 20)
    )
    assert unknown.status is TemporalAuditStatus.INDETERMINATE
    assert {item.code for item in unknown.findings} == {
        TemporalFindingCode.EVENT_AVAILABILITY_UNKNOWN,
        TemporalFindingCode.EVENT_BARRIER_UNKNOWN,
    }


def test_strategy_decision_and_order_intent_match_independent_next_open_boundary() -> None:
    auditor = TemporalIntegrityAuditor()
    decision = make_strategy_decision(DAY_NS + 100, 2 * DAY_NS)
    assert auditor.audit_strategy_decision(decision).status is TemporalAuditStatus.PASS
    exact_boundary = make_strategy_decision(DAY_NS, DAY_NS)
    assert auditor.audit_strategy_decision(exact_boundary).status is TemporalAuditStatus.PASS
    wrong_strategy_boundary = make_strategy_decision(DAY_NS + 100, 3 * DAY_NS)
    assert (
        auditor.audit_strategy_decision(wrong_strategy_boundary).status is TemporalAuditStatus.FAIL
    )
    assert auditor.next_utc_daily_open(TimestampNs(DAY_NS + 1)).value == 2 * DAY_NS

    intent = make_order_intent()
    assert auditor.audit_order_intent(intent).status is TemporalAuditStatus.PASS
    wrong_boundary = auditor.audit_order_intent(make_order_intent(eligible=3 * DAY_NS))
    assert wrong_boundary.status is TemporalAuditStatus.FAIL
    assert wrong_boundary.findings[0].code is TemporalFindingCode.EXECUTION_BOUNDARY_MISMATCH

    unknown = auditor.audit_order_intent(make_order_intent(eligible=None))
    assert unknown.status is TemporalAuditStatus.INDETERMINATE
    assert unknown.findings[0].code is TemporalFindingCode.INTENT_EXECUTION_TIME_UNKNOWN


def test_fill_audit_rejects_execution_before_eligibility_or_decision() -> None:
    auditor = TemporalIntegrityAuditor()
    intent = make_order_intent()
    assert (
        auditor.audit_fill(make_fill(execution=2 * DAY_NS), intent).status
        is TemporalAuditStatus.PASS
    )

    early = auditor.audit_fill(make_fill(execution=2 * DAY_NS - 1), intent)
    assert early.status is TemporalAuditStatus.FAIL
    assert early.findings[0].code is TemporalFindingCode.FILL_BEFORE_EXECUTION

    before_decision = auditor.audit_fill(make_fill(execution=50), intent)
    assert before_decision.status is TemporalAuditStatus.FAIL
    assert {item.code for item in before_decision.findings} == {
        TemporalFindingCode.FILL_BEFORE_DECISION,
        TemporalFindingCode.FILL_BEFORE_EXECUTION,
    }


def test_temporal_report_rejects_inconsistent_status_and_finding_combinations() -> None:
    from momentum_research_lab.verification.temporal import (
        TemporalAuditReport,
        TemporalFinding,
        TemporalSeverity,
    )

    with pytest.raises(ValueError, match="passing temporal audit"):
        TemporalAuditReport(
            "invalid",
            TemporalAuditStatus.PASS,
            (
                TemporalFinding(
                    TemporalFindingCode.UNKNOWN_AVAILABILITY_BASIS,
                    "bar:BTCUSDT",
                    TemporalAuditStatus.INDETERMINATE,
                    TemporalSeverity.HIGH,
                    None,
                    100,
                    "availability evidence missing",
                ),
            ),
        )


def make_feature_observation(
    day: int, *, revision: str, cutoff: int, perturb_future: bool
) -> FeatureObservation:
    close = Decimal(str(100 + day * 0.5 + (day % 5) * 0.1))
    quote_volume = Decimal(str(1000 + day * 3 + (day % 7) * 40))
    if perturb_future and day > cutoff:
        close += Decimal("500") + Decimal(day * 2)
        quote_volume *= Decimal("25")
    start = (day - 1) * DAY_NS
    end = day * DAY_NS
    available = end + 5
    bar = DailyBar(
        INSTRUMENT,
        VENUE,
        MarketDataInterval.ONE_DAY,
        TimestampNs(start),
        TimestampNs(end),
        TimestampNs(available),
        Price(close),
        Price(close + Decimal("2")),
        Price(close - Decimal("2")),
        Price(close),
        Quantity(Decimal("10")),
        SOURCE,
        f"canonical-record-{day}",
        quote_volume=quote_volume,
        availability_basis=AvailabilityBasis.MODELED,
        availability_model_id="stage8-controlled-delay-v1",
        availability_model_parameters=(("delay_ns", "5"),),
    )
    context = FeatureContext(
        INSTRUMENT,
        VENUE,
        MarketDataInterval.ONE_DAY,
        TimestampNs(end),
        TimestampNs(available),
        DatasetId("stage8-causality"),
        DatasetRevisionId(revision),
        RunId("stage8-causality-run"),
        EventId(f"stage8-causality-bar-{day}"),
        "a" * 64,
        "1.0.0",
        "b" * 64,
        "float64-v1",
        True,
    )
    return FeatureObservation(bar, context, f"canonical-record-{day}")


def _feature_signature(batch: FeatureBatch) -> tuple[tuple[object, ...], ...]:
    return tuple(
        (
            str(result.feature_id),
            result.value,
            result.validity.status,
            result.validity.reason_code,
            result.observation_ts_ns.value,
            result.available_at_ns.value,
            result.computed_at_ns.value,
            result.input_count,
            result.warmup_required,
            result.warmup_observed,
            result.exact_sign,
        )
        for result in batch.results
    )


def _run_feature_history(
    *, revision: str, cutoff: int, perturb_future: bool
) -> dict[int, FeatureBatch]:
    registry = FeatureRegistry()
    register_initial_feature_library(registry)
    engine = FeatureOrchestrator(registry)
    batches: dict[int, FeatureBatch] = {}
    for day in range(1, cutoff + 2):
        observation = make_feature_observation(
            day, revision=revision, cutoff=cutoff, perturb_future=perturb_future
        )
        batches[day] = engine.process(
            observation,
            computed_at_ns=observation.context.available_at_ns,
        )
    return batches


def test_future_only_perturbations_cannot_change_historical_feature_outputs() -> None:
    for cutoff in (60, 150, 260):
        baseline = _run_feature_history(
            revision=f"baseline-{cutoff}", cutoff=cutoff, perturb_future=False
        )
        perturbed = _run_feature_history(
            revision=f"perturbed-{cutoff}", cutoff=cutoff, perturb_future=True
        )
        for day in range(1, cutoff + 1):
            assert _feature_signature(baseline[day]) == _feature_signature(perturbed[day])

        baseline_next = {str(result.feature_id): result for result in baseline[cutoff + 1].results}
        perturbed_next = {
            str(result.feature_id): result for result in perturbed[cutoff + 1].results
        }
        assert (
            baseline_next["price.simple_return.1d"].value
            != perturbed_next["price.simple_return.1d"].value
        )
        assert (
            baseline_next["volume.quote_log.1d"].value
            != perturbed_next["volume.quote_log.1d"].value
        )


def test_temporal_auditor_detects_tampered_availability_metadata_and_barriers() -> None:
    auditor = TemporalIntegrityAuditor()
    source_without_publication = make_bar()
    object.__setattr__(source_without_publication, "source_published_at_ns", None)
    source_report = auditor.audit_daily_bar(
        source_without_publication, decision_ts_ns=TimestampNs(DAY_NS + 20)
    )
    assert source_report.status is TemporalAuditStatus.INDETERMINATE
    assert source_report.findings[0].code is TemporalFindingCode.MISSING_AVAILABILITY_EVIDENCE

    modeled_without_identity = make_bar(basis=AvailabilityBasis.MODELED)
    object.__setattr__(modeled_without_identity, "availability_model_id", None)
    object.__setattr__(modeled_without_identity, "availability_model_parameters", ())
    modeled_report = auditor.audit_daily_bar(
        modeled_without_identity, decision_ts_ns=TimestampNs(DAY_NS + 20)
    )
    assert modeled_report.status is TemporalAuditStatus.INDETERMINATE
    assert modeled_report.findings[0].code is TemporalFindingCode.MISSING_AVAILABILITY_EVIDENCE

    event = make_event()
    object.__setattr__(event, "barrier_ts_ns", TimestampNs(DAY_NS + 5))
    event_report = auditor.audit_event(event, decision_ts_ns=TimestampNs(DAY_NS + 20))
    assert event_report.status is TemporalAuditStatus.FAIL
    assert event_report.findings[0].code is TemporalFindingCode.EVENT_BARRIER_BEFORE_AVAILABILITY


def test_temporal_auditor_checks_expired_pit_validity_and_missing_fill_eligibility() -> None:
    auditor = TemporalIntegrityAuditor()
    expired = auditor.audit_pit_candidate(
        make_pit_candidate(valid_to=DAY_NS + 10),
        decision_ts_ns=TimestampNs(DAY_NS + 20),
        snapshot_cutoff_ns=TimestampNs(DAY_NS + 20),
    )
    assert expired.status is TemporalAuditStatus.FAIL
    assert expired.findings[0].code is TemporalFindingCode.RECORD_NOT_VALID_AT_DECISION

    no_eligibility = make_order_intent(eligible=None)
    unknown_fill = auditor.audit_fill(make_fill(execution=DAY_NS + 150), no_eligibility)
    assert unknown_fill.status is TemporalAuditStatus.INDETERMINATE
    assert unknown_fill.findings[0].code is TemporalFindingCode.INTENT_EXECUTION_TIME_UNKNOWN


def test_temporal_auditor_defensively_detects_corrupted_decision_and_order_timestamps() -> None:
    auditor = TemporalIntegrityAuditor()

    invalid_intent = object.__new__(OrderIntent)
    object.__setattr__(invalid_intent, "order_id", OrderId("tampered-order"))
    object.__setattr__(invalid_intent, "decision_ts_ns", TimestampNs(DAY_NS + 100))
    object.__setattr__(invalid_intent, "eligible_execution_timestamp_ns", TimestampNs(DAY_NS + 50))
    report = auditor.audit_order_intent(invalid_intent)
    assert report.status is TemporalAuditStatus.FAIL
    assert {item.code for item in report.findings} == {
        TemporalFindingCode.EXECUTION_BEFORE_DECISION,
        TemporalFindingCode.EXECUTION_BOUNDARY_MISMATCH,
        TemporalFindingCode.EXECUTION_NOT_STRICTLY_AFTER_DECISION,
    }

    boundary_intent = object.__new__(OrderIntent)
    object.__setattr__(boundary_intent, "order_id", OrderId("boundary-order"))
    object.__setattr__(boundary_intent, "decision_ts_ns", TimestampNs(DAY_NS))
    object.__setattr__(boundary_intent, "eligible_execution_timestamp_ns", TimestampNs(DAY_NS))
    boundary_report = auditor.audit_order_intent(boundary_intent)
    assert boundary_report.status is TemporalAuditStatus.FAIL
    assert (
        boundary_report.findings[0].code
        is TemporalFindingCode.EXECUTION_NOT_STRICTLY_AFTER_DECISION
    )

    invalid_decision = object.__new__(StrategyDecision)
    object.__setattr__(invalid_decision, "decision_id", "tampered-decision")
    object.__setattr__(invalid_decision, "decision_ts_ns", TimestampNs(DAY_NS + 100))
    object.__setattr__(invalid_decision, "eligible_execution_ts_ns", TimestampNs(DAY_NS + 50))
    decision_report = auditor.audit_strategy_decision(invalid_decision)
    assert decision_report.status is TemporalAuditStatus.FAIL
    assert decision_report.findings[0].code is TemporalFindingCode.EXECUTION_BEFORE_DECISION


def test_temporal_evidence_records_reject_empty_identity_and_inconsistent_report_states() -> None:
    from momentum_research_lab.verification.temporal import (
        TemporalAuditReport,
        TemporalFinding,
        TemporalSeverity,
    )

    with pytest.raises(ValueError, match="identity and diagnostic"):
        TemporalFinding(
            TemporalFindingCode.UNKNOWN_AVAILABILITY_BASIS,
            "",
            TemporalAuditStatus.INDETERMINATE,
            TemporalSeverity.HIGH,
            None,
            None,
            "missing evidence",
        )
    with pytest.raises(ValueError, match="failed temporal audit"):
        TemporalAuditReport("invalid-fail", TemporalAuditStatus.FAIL, ())
    with pytest.raises(ValueError, match="indeterminate temporal audit"):
        TemporalAuditReport("invalid-indeterminate", TemporalAuditStatus.INDETERMINATE, ())
