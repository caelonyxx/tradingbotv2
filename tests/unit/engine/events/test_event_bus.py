from __future__ import annotations

import json
from dataclasses import FrozenInstanceError, replace
from decimal import Decimal

import pytest

from momentum_research_lab.domain.enums import EventPhase, EventType, TimestampBasis
from momentum_research_lab.domain.events import EventEnvelope, EventTimestampBasis
from momentum_research_lab.domain.identifiers import (
    DatasetId,
    DatasetRevisionId,
    EventId,
    InstrumentId,
    RunId,
    SourceId,
)
from momentum_research_lab.domain.primitives import Price, TimestampNs
from momentum_research_lab.engine.errors import (
    EventSchemaError,
    HandlerExecutionError,
    HandlerRegistrationError,
    IdempotencyConflictError,
    InvalidDerivedEventError,
    UnhandledEventError,
    UnsupportedEventError,
)
from momentum_research_lab.engine.events import (
    BarClosePayload,
    BarOpenPayload,
    DataGapPayload,
    DispatchStatus,
    DuplicateReason,
    EventBus,
    EventDefinition,
    EventRegistry,
    HandlerRegistration,
    HandlerResult,
    IdempotencyLedger,
    IdempotencySnapshot,
    MarketDataReferencePayload,
    ReplayStartedPayload,
    StateTransitionProposal,
    TargetPortfolioProposedPayload,
    build_default_event_registry,
    canonical_event_id,
    decision_cycle_id,
    derived_event_id,
    event_content_digest,
    event_idempotency_key,
    market_data_event_id,
    market_data_idempotency_key,
)

SOURCE = SourceId("stage4-test-source")
INSTRUMENT = InstrumentId("BINANCE:BTCUSDT")
DATASET = DatasetId("daily-bars")
REVISION = DatasetRevisionId("dataset-revision-1")
RUN = RunId("run-1")
BARRIER = TimestampNs(250)
INGEST_TIME = TimestampNs(300)
EXCHANGE_TIME = TimestampNs(100)
RECEIVE_TIME = TimestampNs(200)
AVAILABLE_TIME = TimestampNs(250)


def market_payload(
    revision: str = "bar-revision-1", *, event_kind: str = "BAR_CLOSE"
) -> MarketDataReferencePayload:
    return MarketDataReferencePayload(
        dataset_id=DATASET,
        dataset_revision_id=REVISION,
        instrument_id=INSTRUMENT,
        source_id=SOURCE,
        source_record_id="bar-open-100",
        source_revision_id=revision,
        interval="1d",
        event_kind=event_kind,
        valid_from_ns=TimestampNs(100),
        valid_to_ns=TimestampNs(200),
    )


def bar_close_payload(revision: str = "bar-revision-1") -> BarClosePayload:
    return BarClosePayload(
        reference=market_payload(revision),
        open_price=Price(Decimal("100")),
        high_price=Price(Decimal("110")),
        low_price=Price(Decimal("95")),
        close_price=Price(Decimal("105")),
        base_volume=Decimal("12.5"),
        quote_volume=Decimal("1312.5"),
        trade_count=17,
    )


def event(
    *,
    event_type: EventType = EventType.BAR_CLOSE,
    payload: object | None = None,
    ingest_sequence: int = 9,
    source_sequence: int = -1,
    source_rank: int = 2,
    producer_category: str | None = None,
    idempotency_key: str | None = None,
    barrier_ts_ns: TimestampNs = BARRIER,
    ingest_ts_ns: TimestampNs | None = INGEST_TIME,
    exchange_ts_ns: TimestampNs | None = EXCHANGE_TIME,
    recv_ts_ns: TimestampNs | None = RECEIVE_TIME,
    available_at_ns: TimestampNs | None = AVAILABLE_TIME,
    instrument_id: InstrumentId | None = INSTRUMENT,
    source_record_ordinal: int | None = 3,
    correlation_id: EventId | None = None,
    causation_id: EventId | None = None,
    phase: EventPhase | None = None,
) -> EventEnvelope:
    phase_by_type = {
        EventType.BAR_CLOSE: EventPhase.BAR_CLOSE,
        EventType.BAR_OPEN: EventPhase.BAR_OPEN,
        EventType.DATA_GAP: EventPhase.DATA_QUALITY,
        EventType.REPLAY_STARTED: EventPhase.CONFIG_AND_REPLAY,
        EventType.TARGET_PORTFOLIO_PROPOSED: EventPhase.TARGET_PROPOSAL,
    }
    selected_phase = phase or phase_by_type[event_type]
    sequence = source_sequence
    priority = selected_phase.value * 1000 + source_rank
    event_id = canonical_event_id(
        run_id=RUN,
        barrier_ts_ns=barrier_ts_ns,
        source_priority=priority,
        source_sequence=sequence,
        ingest_sequence=ingest_sequence,
        event_type=event_type,
        instrument_id=instrument_id,
    )
    if payload is None:
        if event_type is EventType.BAR_CLOSE:
            payload = bar_close_payload()
        elif event_type is EventType.BAR_OPEN:
            payload = BarOpenPayload(market_payload(event_kind="BAR_OPEN"), Price(Decimal("100")))
        elif event_type is EventType.DATA_GAP:
            payload = DataGapPayload(
                SOURCE,
                INSTRUMENT,
                TimestampNs(100),
                TimestampNs(200),
                2,
                0,
            )
        elif event_type is EventType.REPLAY_STARTED:
            payload = ReplayStartedPayload(RUN, 0)
        elif event_type is EventType.TARGET_PORTFOLIO_PROPOSED:
            payload = TargetPortfolioProposedPayload(
                "proposal-1", ((INSTRUMENT, Decimal("0.4")),)
            )
        else:
            raise ValueError(f"test helper has no default payload for {event_type}")
    category_by_type = {
        EventType.BAR_CLOSE: "market-data",
        EventType.BAR_OPEN: "market-data",
        EventType.DATA_GAP: "data-quality",
        EventType.REPLAY_STARTED: "system",
        EventType.TARGET_PORTFOLIO_PROPOSED: "allocator",
    }
    category = producer_category or category_by_type[event_type]
    is_market = event_type in {EventType.BAR_CLOSE, EventType.BAR_OPEN}
    if idempotency_key is None:
        if is_market and isinstance(payload, (BarOpenPayload, BarClosePayload)):
            reference = payload.reference
            idempotency_key = market_data_idempotency_key(
                source_id=reference.source_id,
                instrument_id=reference.instrument_id,
                interval=reference.interval,
                source_record_id=reference.source_record_id,
                source_revision_id=reference.source_revision_id,
            )
        else:
            idempotency_key = event_idempotency_key(event_id)
    selected_correlation = correlation_id or decision_cycle_id(RUN, barrier_ts_ns)
    ts_basis = EventTimestampBasis(
        exchange=(
            TimestampBasis.SOURCE if exchange_ts_ns is not None else TimestampBasis.UNAVAILABLE
        ),
        receive=(TimestampBasis.SYSTEM if recv_ts_ns is not None else TimestampBasis.UNAVAILABLE),
        ingest=(
            TimestampBasis.SYSTEM
            if ingest_ts_ns is not None
            else TimestampBasis.UNAVAILABLE
        ),
        availability=(
            TimestampBasis.SOURCE
            if is_market and available_at_ns is not None
            else (
                TimestampBasis.SIMULATED
                if available_at_ns is not None
                else TimestampBasis.UNAVAILABLE
            )
        ),
        barrier=TimestampBasis.SIMULATED,
    )
    return EventEnvelope(
        event_id=event_id,
        event_type=event_type,
        run_id=RUN,
        phase=selected_phase,
        source_id=SOURCE,
        producer_category=category,
        source_rank=source_rank,
        source_priority=priority,
        ingest_sequence=ingest_sequence,
        ingest_ts_ns=ingest_ts_ns,
        barrier_ts_ns=barrier_ts_ns,
        schema_version=1,
        payload=payload,
        idempotency_key=idempotency_key,
        correlation_id=selected_correlation,
        ts_basis=ts_basis,
        source_sequence=sequence,
        source_record_ordinal=source_record_ordinal,
        instrument_id=instrument_id,
        exchange_ts_ns=exchange_ts_ns,
        recv_ts_ns=recv_ts_ns,
        available_at_ns=available_at_ns,
        causation_id=causation_id,
    )


def test_envelope_preserves_distinct_time_and_sequence_domains() -> None:
    item = event()
    assert item.exchange_ts_ns == TimestampNs(100)
    assert item.recv_ts_ns == TimestampNs(200)
    assert item.ingest_ts_ns == TimestampNs(300)
    assert item.available_at_ns == TimestampNs(250)
    assert item.barrier_ts_ns == TimestampNs(250)
    assert item.source_sequence == -1
    assert item.source_record_ordinal == 3
    assert item.ingest_sequence == 9
    assert item.source_priority == EventPhase.BAR_CLOSE.value * 1000 + 2
    assert item.ordering_key == (250, 30002, -1, 9)
    with pytest.raises(FrozenInstanceError):
        item.source_priority = 5  # type: ignore[misc]


@pytest.mark.parametrize(
    "kwargs",
    [
        {"source_sequence": -2},
        {"source_record_ordinal": -1},
        {"ingest_sequence": -1},
        {"source_rank": 1000},
        {"source_priority": 1},
        {"available_at_ns": TimestampNs(300), "barrier_ts_ns": TimestampNs(299)},
        {"idempotency_key": " "},
        {
            "recv_ts_ns": None,
            "ts_basis": EventTimestampBasis(
                TimestampBasis.SOURCE,
                TimestampBasis.SYSTEM,
                TimestampBasis.SYSTEM,
                TimestampBasis.SOURCE,
                TimestampBasis.SIMULATED,
            ),
        },
    ],
)
def test_envelope_rejects_invalid_ordering_metadata(kwargs: dict[str, object]) -> None:
    values = (
        event().__dict__
        if hasattr(event(), "__dict__")
        else {field: getattr(event(), field) for field in EventEnvelope.__dataclass_fields__}
    )
    values.update(kwargs)
    with pytest.raises((ValueError, TypeError)):
        EventEnvelope(**values)  # type: ignore[arg-type]


def test_missing_receive_timestamp_is_explicitly_unavailable() -> None:
    item = event(recv_ts_ns=None)
    assert item.recv_ts_ns is None
    assert item.ts_basis.receive is TimestampBasis.UNAVAILABLE


def test_default_registry_is_complete_and_explicit() -> None:
    registry = build_default_event_registry()
    assert {item.event_type for item in registry.definitions} == set(EventType)
    assert registry.validate(event()).producer_category == "market-data"
    assert (
        registry.validate(event(event_type=EventType.DATA_GAP)).producer_category
        == "data-quality"
    )
    assert registry.validate(event(event_type=EventType.BAR_OPEN)).payload_type is BarOpenPayload


def test_registry_rejects_payload_schema_version_and_producer_mismatch() -> None:
    registry = build_default_event_registry()
    with pytest.raises(EventSchemaError, match="payload"):
        registry.validate(event(payload=ReplayStartedPayload(RUN, 0)))
    wrong_version = replace(event(), schema_version=2)
    with pytest.raises(EventSchemaError, match="schema version"):
        registry.validate(wrong_version)
    with pytest.raises(EventSchemaError, match="producer category"):
        registry.validate(event(producer_category="untrusted-producer"))


def test_registry_rejects_noncanonical_event_identity() -> None:
    registry = build_default_event_registry()
    forged = replace(event(), event_id=EventId("evt-" + "0" * 64))
    with pytest.raises(EventSchemaError, match="canonical run/order identity"):
        registry.validate(forged)


def test_registry_rejects_conflicting_definitions_and_unknown_types() -> None:
    registry = EventRegistry()
    definition = EventDefinition(
        EventType.BAR_CLOSE,
        BarClosePayload,
        1,
        "market-data",
        EventPhase.BAR_CLOSE,
    )
    registry.register(definition)
    registry.register(definition)
    with pytest.raises(EventSchemaError, match="conflicting"):
        registry.register(EventDefinition(EventType.BAR_CLOSE, ReplayStartedPayload, 1, "system"))
    with pytest.raises(UnsupportedEventError):
        EventRegistry().definition(EventType.BAR_CLOSE)


def test_market_data_event_identity_and_idempotency_are_separate() -> None:
    first = market_data_event_id(
        run_id=RUN,
        barrier_ts_ns=BARRIER,
        source_priority=30002,
        source_sequence=-1,
        ingest_sequence=9,
        event_type=EventType.BAR_CLOSE,
        instrument_id=INSTRUMENT,
    )
    repeated = market_data_event_id(
        run_id=RUN,
        barrier_ts_ns=BARRIER,
        source_priority=30002,
        source_sequence=-1,
        ingest_sequence=9,
        event_type=EventType.BAR_CLOSE,
        instrument_id=INSTRUMENT,
    )
    corrected = market_data_event_id(
        run_id=RUN,
        barrier_ts_ns=BARRIER,
        source_priority=30002,
        source_sequence=7,
        ingest_sequence=10,
        event_type=EventType.BAR_CLOSE,
        instrument_id=INSTRUMENT,
    )
    first_key = market_data_idempotency_key(
        source_id=SOURCE,
        instrument_id=INSTRUMENT,
        interval="1d",
        source_record_id="open-100",
        source_revision_id="revision-a",
    )
    corrected_key = market_data_idempotency_key(
        source_id=SOURCE,
        instrument_id=INSTRUMENT,
        interval="1d",
        source_record_id="open-100",
        source_revision_id="revision-b",
    )
    assert first == repeated
    assert first != corrected
    assert first_key != corrected_key
    assert str(first).startswith("evt-")


def test_event_content_digest_excludes_physical_ingestion_time() -> None:
    first = event()
    later_physical_ingest = event(ingest_ts_ns=TimestampNs(301))
    unavailable_physical_ingest = event(ingest_ts_ns=None)
    assert first.event_id == later_physical_ingest.event_id
    assert event_content_digest(first) == event_content_digest(later_physical_ingest)
    assert event_content_digest(first) == event_content_digest(unavailable_physical_ingest)
    assert unavailable_physical_ingest.ts_basis.ingest is TimestampBasis.UNAVAILABLE


def test_event_bus_uses_stable_priority_then_handler_identity_order() -> None:
    calls: list[str] = []
    bus = EventBus(build_default_event_registry())
    for handler_id, priority in (("zeta", 10), ("alpha", 10), ("early", 5)):
        bus.register_handler(
            HandlerRegistration(
                handler_id,
                frozenset({EventType.BAR_CLOSE}),
                priority,
                lambda item, identity=handler_id: calls.append(identity) or HandlerResult(identity),
            )
        )
    result = bus.dispatch(event())
    assert calls == ["early", "alpha", "zeta"]
    assert result.status is DispatchStatus.PREPARED
    assert [item.handler_id for item in result.handler_results] == calls
    bus.commit(result)
    assert len(bus.ledger) == 1


def test_event_bus_duplicate_event_and_idempotency_key_are_distinguished() -> None:
    bus = EventBus(build_default_event_registry())
    bus.register_handler(
        HandlerRegistration(
            "consumer", frozenset({EventType.BAR_CLOSE}), 0, lambda _: HandlerResult("consumer")
        )
    )
    prepared = bus.dispatch(event())
    pending_duplicate = bus.dispatch(
        event(ingest_sequence=10, idempotency_key=event().idempotency_key)
    )
    assert pending_duplicate.duplicate_reason is DuplicateReason.IDEMPOTENCY_KEY_IN_FLIGHT
    bus.commit(prepared)
    committed_duplicate = bus.dispatch(
        event(ingest_sequence=11, idempotency_key=event().idempotency_key)
    )
    assert committed_duplicate.duplicate_reason is DuplicateReason.IDEMPOTENCY_KEY
    same_id = bus.dispatch(event())
    assert same_id.duplicate_reason is DuplicateReason.EVENT_ID


def test_event_bus_handler_failure_releases_pending_idempotency_reservation() -> None:
    bus = EventBus(build_default_event_registry())

    def fail(_: EventEnvelope) -> HandlerResult:
        raise RuntimeError("handler failed")

    bus.register_handler(HandlerRegistration("failing", frozenset({EventType.BAR_CLOSE}), 0, fail))
    with pytest.raises(HandlerExecutionError):
        bus.dispatch(event())
    assert len(bus.ledger) == 0


def test_event_bus_requires_a_handler() -> None:
    bus = EventBus(build_default_event_registry())
    with pytest.raises(UnhandledEventError):
        bus.dispatch(event())
    assert len(bus.ledger) == 0


def test_derived_event_must_preserve_causality_and_decision_cycle() -> None:
    parent = event()
    child = event(
        event_type=EventType.REPLAY_STARTED,
        ingest_sequence=10,
        source_sequence=-1,
        exchange_ts_ns=None,
        recv_ts_ns=None,
        available_at_ns=TimestampNs(251),
        barrier_ts_ns=TimestampNs(251),
        instrument_id=None,
        source_record_ordinal=None,
        correlation_id=parent.correlation_id,
        causation_id=parent.event_id,
    )
    assert child.event_id == derived_event_id(
        run_id=RUN,
        barrier_ts_ns=TimestampNs(251),
        source_priority=10002,
        source_sequence=-1,
        ingest_sequence=10,
        event_type=EventType.REPLAY_STARTED,
        instrument_id=None,
    )
    bus = EventBus(build_default_event_registry())
    bus.register_handler(
        HandlerRegistration(
            "producer",
            frozenset({EventType.BAR_CLOSE}),
            0,
            lambda _: HandlerResult("producer", derived_events=(child,)),
        )
    )
    result = bus.dispatch(parent)
    assert result.handler_results[0].derived_events == (child,)
    bus.commit(result)


def test_derived_event_with_wrong_causation_is_rejected() -> None:
    parent = event()
    child = event(
        event_type=EventType.REPLAY_STARTED,
        ingest_sequence=10,
        source_sequence=-1,
        exchange_ts_ns=None,
        recv_ts_ns=None,
        available_at_ns=TimestampNs(251),
        barrier_ts_ns=TimestampNs(251),
        instrument_id=None,
        source_record_ordinal=None,
        correlation_id=parent.correlation_id,
        causation_id=EventId("other-parent"),
    )
    bus = EventBus(build_default_event_registry())
    bus.register_handler(
        HandlerRegistration(
            "producer",
            frozenset({EventType.BAR_CLOSE}),
            0,
            lambda _: HandlerResult("producer", derived_events=(child,)),
        )
    )
    with pytest.raises(InvalidDerivedEventError):
        bus.dispatch(parent)
    assert len(bus.ledger) == 0


def test_handler_identity_must_be_unique() -> None:
    bus = EventBus(build_default_event_registry())
    registration = HandlerRegistration(
        "consumer", frozenset({EventType.BAR_CLOSE}), 0, lambda _: HandlerResult("consumer")
    )
    bus.register_handler(registration)
    with pytest.raises(HandlerRegistrationError):
        bus.register_handler(registration)


def test_idempotency_snapshot_restores_committed_keys_only() -> None:
    ledger = IdempotencyLedger(max_entries=3)
    ledger.mark_applied(EventId("one"), "key-one", "a" * 64)
    pending = ledger.begin(EventId("two"), "key-two", "b" * 64)
    assert pending is None
    restored = IdempotencyLedger.restore(ledger.snapshot(), max_entries=3)
    assert (
        restored.duplicate_reason(EventId("one"), "key-one", "a" * 64)
        is DuplicateReason.EVENT_ID
    )
    assert restored.duplicate_reason(EventId("two"), "key-two", "b" * 64) is None
    assert len(restored) == 1


def test_idempotency_retention_is_bounded_and_oldest_entry_is_evicted() -> None:
    ledger = IdempotencyLedger(max_entries=2)
    ledger.mark_applied(EventId("one"), None, "a" * 64)
    ledger.mark_applied(EventId("two"), None, "b" * 64)
    ledger.mark_applied(EventId("three"), None, "c" * 64)
    assert len(ledger) == 2
    assert ledger.duplicate_reason(EventId("one"), None, "a" * 64) is None
    assert ledger.duplicate_reason(EventId("three"), None, "c" * 64) is DuplicateReason.EVENT_ID


def test_idempotency_snapshot_rejects_duplicate_keys() -> None:
    with pytest.raises(ValueError, match="duplicate identities"):
        IdempotencySnapshot(1, (("one", "same", "a" * 64), ("two", "same", "b" * 64)))


def test_event_id_reuse_with_changed_content_is_an_integrity_conflict() -> None:
    bus = EventBus(build_default_event_registry())
    bus.register_handler(
        HandlerRegistration(
            "consumer", frozenset({EventType.BAR_CLOSE}), 0, lambda _: HandlerResult("consumer")
        )
    )
    prepared = bus.dispatch(event())
    bus.commit(prepared)
    with pytest.raises(IdempotencyConflictError, match="different envelope content"):
        bus.dispatch(event(payload=bar_close_payload("corrected-revision")))


def test_same_pending_event_id_is_detected_as_in_flight() -> None:
    bus = EventBus(build_default_event_registry())
    bus.register_handler(
        HandlerRegistration(
            "consumer", frozenset({EventType.BAR_CLOSE}), 0, lambda _: HandlerResult("consumer")
        )
    )
    bus.dispatch(event())
    duplicate = bus.dispatch(event())
    assert duplicate.duplicate_reason is DuplicateReason.EVENT_ID_IN_FLIGHT


def test_abort_releases_reservation_for_retry() -> None:
    bus = EventBus(build_default_event_registry())
    bus.register_handler(
        HandlerRegistration(
            "consumer", frozenset({EventType.BAR_CLOSE}), 0, lambda _: HandlerResult("consumer")
        )
    )
    prepared = bus.dispatch(event())
    bus.abort(prepared)
    retried = bus.dispatch(event())
    assert retried.status is DispatchStatus.PREPARED
    bus.commit(retried)


def test_stable_event_idempotency_key_helper() -> None:
    identity = EventId("event-identity")
    assert event_idempotency_key(identity) == "event:event-identity"


def test_idempotency_key_reuse_with_different_content_is_an_integrity_conflict() -> None:
    bus = EventBus(build_default_event_registry())
    bus.register_handler(
        HandlerRegistration(
            "consumer", frozenset({EventType.BAR_CLOSE}), 0, lambda _: HandlerResult("consumer")
        )
    )
    prepared = bus.dispatch(event())
    bus.commit(prepared)
    with pytest.raises(IdempotencyConflictError, match="idempotency key"):
        bus.dispatch(
            event(
                ingest_sequence=10,
                idempotency_key=event().idempotency_key,
                payload=replace(bar_close_payload(), close_price=Price(Decimal("106"))),
            )
        )


def test_event_registry_round_trips_canonical_typed_payloads() -> None:
    registry = build_default_event_registry()
    original = event()
    encoded = registry.serialize(original)
    restored = registry.deserialize(encoded)
    assert restored == original
    assert registry.serialize(restored) == encoded


def test_event_registry_rejects_unknown_serialized_envelope_fields() -> None:
    registry = build_default_event_registry()
    encoded = registry.serialize(event())
    raw = json.loads(encoded)
    raw["unregistered_field"] = "not-allowed"
    with pytest.raises(EventSchemaError, match="registered schema"):
        registry.deserialize(json.dumps(raw).encode())



def test_handler_registration_rejects_async_callbacks() -> None:
    async def async_handler(_: EventEnvelope) -> HandlerResult:
        return HandlerResult("async-handler")

    with pytest.raises(TypeError, match="synchronous"):
        HandlerRegistration(
            "async-handler",
            frozenset({EventType.BAR_CLOSE}),
            0,
            async_handler,
        )


def test_state_transition_payload_must_be_deeply_immutable() -> None:
    with pytest.raises(TypeError, match="deeply immutable"):
        StateTransitionProposal("transition-1", "update", {"mutable": [1, 2]})
    proposal = StateTransitionProposal("transition-2", "update", ("immutable", Decimal("1")))
    assert proposal.transition_id == "transition-2"


def test_transition_identity_must_be_unique_across_handlers() -> None:
    bus = EventBus(build_default_event_registry())
    proposal = StateTransitionProposal("same-transition", "update", ("immutable",))
    for handler_id in ("first", "second"):
        bus.register_handler(
            HandlerRegistration(
                handler_id,
                frozenset({EventType.BAR_CLOSE}),
                0,
                lambda _, identity=handler_id: HandlerResult(identity, transitions=(proposal,)),
            )
        )
    with pytest.raises(HandlerExecutionError, match="duplicate transition"):
        bus.dispatch(event())
    assert len(bus.ledger) == 0


def test_event_bus_preserves_an_injected_empty_ledger() -> None:
    ledger = IdempotencyLedger()
    bus = EventBus(build_default_event_registry(), ledger)
    assert bus.ledger is ledger



def test_event_registry_round_trips_nested_typed_tuples() -> None:
    registry = build_default_event_registry()
    original = event(event_type=EventType.TARGET_PORTFOLIO_PROPOSED)
    restored = registry.deserialize(registry.serialize(original))
    assert restored == original
    assert restored.payload.weights == ((INSTRUMENT, Decimal("0.4")),)
