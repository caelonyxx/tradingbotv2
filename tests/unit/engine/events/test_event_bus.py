from __future__ import annotations

from dataclasses import FrozenInstanceError, dataclass, replace
from decimal import Decimal

import pytest

from momentum_research_lab.domain.enums import AvailabilityBasis, EventType, MarketDataInterval
from momentum_research_lab.domain.events import EVENT_ENVELOPE_SCHEMA_VERSION, EventEnvelope
from momentum_research_lab.domain.identifiers import (
    DatasetId,
    DatasetRevisionId,
    EventId,
    InstrumentId,
    SourceId,
    VenueId,
)
from momentum_research_lab.domain.market_data import DailyBar
from momentum_research_lab.domain.primitives import Price, Quantity, TimestampNs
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
    DataQualityPayload,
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
    StateTransitionProposal,
    SystemPayload,
    bar_close_event,
    build_default_event_registry,
    derived_event_id,
    event_idempotency_key,
    market_data_event_id,
)
from momentum_research_lab.infrastructure.hashing import sha256_canonical

SOURCE = SourceId("stage4-test-source")
INSTRUMENT = InstrumentId("BINANCE:BTCUSDT")
DATASET = DatasetId("daily-bars")
REVISION = DatasetRevisionId("dataset-revision-1")


def market_payload(revision: str = "bar-revision-1") -> MarketDataReferencePayload:
    return MarketDataReferencePayload(
        dataset_id=DATASET,
        dataset_revision_id=REVISION,
        instrument_id=INSTRUMENT,
        source_id=SOURCE,
        source_record_id="bar-open-100",
        source_revision_id=revision,
        event_kind="BAR_CLOSE",
        valid_from_ns=TimestampNs(100),
        valid_to_ns=TimestampNs(200),
    )


def event(
    event_id: str = "event-1",
    *,
    event_type: EventType = EventType.BAR_CLOSE,
    idempotency_key: str | None = "bar:100:revision-1",
    payload: object | None = None,
    producer_category: str = "market-data",
) -> EventEnvelope:
    return EventEnvelope(
        event_id=EventId(event_id),
        event_type=event_type,
        source_id=SOURCE,
        ingest_ts_ns=TimestampNs(300),
        schema_version=EVENT_ENVELOPE_SCHEMA_VERSION,
        payload=market_payload() if payload is None else payload,
        source_sequence=7,
        exchange_ts_ns=TimestampNs(100),
        recv_ts_ns=TimestampNs(200),
        source_priority=2,
        source_record_ordinal=3,
        ingest_sequence=9,
        available_at_ns=TimestampNs(250),
        barrier_ts_ns=TimestampNs(250),
        idempotency_key=idempotency_key,
        producer_category=producer_category,
    )


def test_envelope_preserves_distinct_time_and_sequence_domains() -> None:
    item = event()
    assert item.exchange_ts_ns == TimestampNs(100)
    assert item.recv_ts_ns == TimestampNs(200)
    assert item.ingest_ts_ns == TimestampNs(300)
    assert item.available_at_ns == TimestampNs(250)
    assert item.barrier_ts_ns == TimestampNs(250)
    assert item.source_sequence == 7
    assert item.source_record_ordinal == 3
    assert item.ingest_sequence == 9
    with pytest.raises(FrozenInstanceError):
        item.source_priority = 5  # type: ignore[misc]


@pytest.mark.parametrize(
    "kwargs",
    [
        {"source_sequence": -1},
        {"source_record_ordinal": -1},
        {"ingest_sequence": -1},
        {"source_priority": True},
        {"available_at_ns": TimestampNs(300), "barrier_ts_ns": TimestampNs(299)},
        {"idempotency_key": " "},
    ],
)
def test_envelope_rejects_invalid_ordering_metadata(kwargs: dict[str, object]) -> None:
    values: dict[str, object] = {
        "event_id": EventId("invalid-event"),
        "event_type": EventType.BAR_CLOSE,
        "source_id": SOURCE,
        "ingest_ts_ns": TimestampNs(300),
        "schema_version": 1,
        "payload": market_payload(),
        "available_at_ns": TimestampNs(250),
        "barrier_ts_ns": TimestampNs(250),
    }
    values.update(kwargs)
    with pytest.raises(ValueError):
        EventEnvelope(**values)  # type: ignore[arg-type]


def test_default_registry_is_complete_and_explicit() -> None:
    registry = build_default_event_registry()
    assert {item.event_type for item in registry.definitions} == set(EventType)
    assert registry.validate(event()).producer_category == "market-data"
    assert (
        registry.validate(
            event(
                "quality-event",
                event_type=EventType.DATA_GAP,
                idempotency_key=None,
                payload=DataQualityPayload("MISSING_BAR", "WARNING", "daily bar missing"),
                producer_category="data-quality",
            )
        ).producer_category
        == "data-quality"
    )


def test_registry_rejects_payload_and_schema_version_mismatch() -> None:
    registry = build_default_event_registry()
    with pytest.raises(EventSchemaError, match="payload"):
        registry.validate(
            event(
                "bad-payload",
                payload=SystemPayload("replay-start"),
            )
        )
    wrong_version = EventEnvelope(
        EventId("wrong-version"),
        EventType.BAR_CLOSE,
        SOURCE,
        TimestampNs(300),
        1,
        market_payload(),
    )
    with pytest.raises(EventSchemaError, match="schema version"):
        registry.validate(wrong_version)


def test_registry_rejects_conflicting_definitions_and_unknown_types() -> None:
    registry = EventRegistry()
    definition = EventDefinition(
        EventType.BAR_CLOSE,
        MarketDataReferencePayload,
        EVENT_ENVELOPE_SCHEMA_VERSION,
        "market-data",
    )
    registry.register(definition)
    registry.register(definition)
    with pytest.raises(EventSchemaError, match="conflicting"):
        registry.register(
            EventDefinition(
                EventType.BAR_CLOSE,
                SystemPayload,
                EVENT_ENVELOPE_SCHEMA_VERSION,
                "system",
            )
        )
    with pytest.raises(UnsupportedEventError):
        EventRegistry().definition(EventType.BAR_CLOSE)


def test_market_data_event_identity_includes_source_revision() -> None:
    first = market_data_event_id(
        source_id=SOURCE,
        instrument_id=INSTRUMENT,
        interval="1d",
        source_record_id="open-100",
        source_revision_id="revision-a",
    )
    repeated = market_data_event_id(
        source_id=SOURCE,
        instrument_id=INSTRUMENT,
        interval="1d",
        source_record_id="open-100",
        source_revision_id="revision-a",
    )
    corrected = market_data_event_id(
        source_id=SOURCE,
        instrument_id=INSTRUMENT,
        interval="1d",
        source_record_id="open-100",
        source_revision_id="revision-b",
    )
    assert first == repeated
    assert first != corrected
    assert str(first).startswith("evt-")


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
    pending_duplicate = bus.dispatch(event("event-2"))
    assert pending_duplicate.duplicate_reason is DuplicateReason.IDEMPOTENCY_KEY_IN_FLIGHT
    bus.commit(prepared)
    committed_duplicate = bus.dispatch(event("event-3"))
    assert committed_duplicate.duplicate_reason is DuplicateReason.IDEMPOTENCY_KEY
    same_id = bus.dispatch(event())
    assert same_id.duplicate_reason is DuplicateReason.EVENT_ID


def test_event_bus_handler_failure_releases_pending_idempotency_reservation() -> None:
    bus = EventBus(build_default_event_registry())

    def fail(_: EventEnvelope) -> HandlerResult:
        raise RuntimeError("handler failed")

    bus.register_handler(
        HandlerRegistration("failing", frozenset({EventType.BAR_CLOSE}), 0, fail)
    )
    with pytest.raises(HandlerExecutionError):
        bus.dispatch(event())
    assert len(bus.ledger) == 0
    assert (
        bus.ledger.duplicate_reason(
            EventId("event-1"), "bar:100:revision-1", sha256_canonical(event())
        )
        is None
    )


def test_event_bus_requires_a_handler() -> None:
    bus = EventBus(build_default_event_registry())
    with pytest.raises(UnhandledEventError):
        bus.dispatch(event())
    assert len(bus.ledger) == 0


def test_derived_event_must_preserve_causality() -> None:
    parent = event()
    child_id = derived_event_id(
        parent_event_id=parent.event_id,
        handler_id="producer",
        derived_ordinal=0,
        event_type=EventType.REPLAY_STARTED,
    )
    child = EventEnvelope(
        child_id,
        EventType.REPLAY_STARTED,
        SOURCE,
        TimestampNs(300),
        EVENT_ENVELOPE_SCHEMA_VERSION,
        SystemPayload("replay-start"),
        available_at_ns=TimestampNs(250),
        barrier_ts_ns=TimestampNs(250),
        correlation_id=parent.event_id,
        causation_id=parent.event_id,
        producer_category="system",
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
    child = EventEnvelope(
        EventId("orphan-child"),
        EventType.REPLAY_STARTED,
        SOURCE,
        TimestampNs(300),
        EVENT_ENVELOPE_SCHEMA_VERSION,
        SystemPayload("replay-start"),
        available_at_ns=TimestampNs(250),
        barrier_ts_ns=TimestampNs(250),
        correlation_id=parent.event_id,
        causation_id=EventId("other-parent"),
        producer_category="system",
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
    ledger.mark_applied(EventId("one"), "key-one", sha256_canonical({"event": "one"}))
    pending = ledger.begin(EventId("two"), "key-two", sha256_canonical({"event": "two"}))
    assert pending is None
    restored = IdempotencyLedger.restore(ledger.snapshot(), max_entries=3)
    assert (
        restored.duplicate_reason(
            EventId("one"), "key-one", sha256_canonical({"event": "one"})
        )
        is DuplicateReason.EVENT_ID
    )
    assert (
        restored.duplicate_reason(
            EventId("two"), "key-two", sha256_canonical({"event": "two"})
        )
        is None
    )
    assert len(restored) == 1


def test_idempotency_retention_is_bounded_and_oldest_entry_is_evicted() -> None:
    ledger = IdempotencyLedger(max_entries=2)
    ledger.mark_applied(EventId("one"), None, sha256_canonical({"event": "one"}))
    ledger.mark_applied(EventId("two"), None, sha256_canonical({"event": "two"}))
    ledger.mark_applied(EventId("three"), None, sha256_canonical({"event": "three"}))
    assert len(ledger) == 2
    assert ledger.duplicate_reason(EventId("one"), None, sha256_canonical({"event": "one"})) is None
    assert (
        ledger.duplicate_reason(
            EventId("three"), None, sha256_canonical({"event": "three"})
        )
        is DuplicateReason.EVENT_ID
    )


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
        bus.dispatch(event(payload=market_payload("corrected-revision")))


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
        bus.dispatch(event("event-with-changed-content", payload=market_payload("revision-2")))


def test_registry_rejects_unapproved_producer_category() -> None:
    registry = build_default_event_registry()
    with pytest.raises(EventSchemaError, match="producer category"):
        registry.validate(event(producer_category="untrusted-producer"))



@dataclass(frozen=True, slots=True)
class OptionalPayload:
    required_value: str | None


def test_registry_checks_required_payload_fields_and_serializes_canonically() -> None:
    registry = EventRegistry()
    registry.register(
        EventDefinition(
            EventType.BAR_CLOSE,
            OptionalPayload,
            EVENT_ENVELOPE_SCHEMA_VERSION,
            "market-data",
            ("required_value",),
        )
    )
    invalid = event(payload=OptionalPayload(None))
    with pytest.raises(EventSchemaError, match="required fields"):
        registry.validate(invalid)
    valid = event(payload=OptionalPayload("present"))
    assert registry.serialize(valid) == registry.serialize(valid)


def test_registry_rejects_unknown_serializer_implementation() -> None:
    registry = EventRegistry()
    registry.register(
        EventDefinition(
            EventType.BAR_CLOSE,
            MarketDataReferencePayload,
            EVENT_ENVELOPE_SCHEMA_VERSION,
            "market-data",
            serializer_id="unsupported-serializer",
        )
    )
    with pytest.raises(EventSchemaError, match="serializer is unavailable"):
        registry.serialize(event())


def test_stage3_daily_bar_factory_preserves_availability_and_pinned_revision() -> None:
    bar_end = TimestampNs(200)
    bar = DailyBar(
        instrument_id=INSTRUMENT,
        venue_id=VenueId("BINANCE"),
        interval=MarketDataInterval.ONE_DAY,
        bar_start_ns=TimestampNs(100),
        bar_end_ns=bar_end,
        available_at_ns=TimestampNs(250),
        open=Price(Decimal("10")),
        high=Price(Decimal("12")),
        low=Price(Decimal("9")),
        close=Price(Decimal("11")),
        base_volume=Quantity(Decimal("100")),
        source_id=SOURCE,
        revision_id="source-revision-1",
        physical_ingested_at_ns=TimestampNs(300),
        source_published_at_ns=TimestampNs(250),
        availability_basis=AvailabilityBasis.SOURCE,
    )
    first = bar_close_event(
        bar,
        dataset_id=DATASET,
        dataset_revision_id=REVISION,
        source_record_id="bar-open-100",
        ingest_ts_ns=TimestampNs(300),
        ingest_sequence=10,
        source_record_ordinal=5,
    )
    repeated = bar_close_event(
        bar,
        dataset_id=DATASET,
        dataset_revision_id=REVISION,
        source_record_id="bar-open-100",
        ingest_ts_ns=TimestampNs(300),
        ingest_sequence=10,
        source_record_ordinal=5,
    )
    assert first.event_id == repeated.event_id
    assert first.event_type is EventType.BAR_CLOSE
    assert first.exchange_ts_ns == bar_end
    assert first.available_at_ns == TimestampNs(250)
    assert first.barrier_ts_ns == TimestampNs(250)
    assert first.ingest_ts_ns == TimestampNs(300)
    assert first.recv_ts_ns is None
    assert first.producer_category == "market-data"
    assert isinstance(first.payload, MarketDataReferencePayload)
    assert first.payload.dataset_revision_id == REVISION
    assert first.payload.source_revision_id == "source-revision-1"


def test_registry_requires_barrier_for_dispatch_and_availability_for_market_data() -> None:
    registry = build_default_event_registry()
    with pytest.raises(EventSchemaError, match="envelope is missing"):
        registry.validate(replace(event(), barrier_ts_ns=None))
    with pytest.raises(EventSchemaError, match="envelope is missing"):
        registry.validate(replace(event(), available_at_ns=None))


def test_root_events_receive_stable_default_idempotency_and_correlation_keys() -> None:
    item = event("root-event", idempotency_key=None)
    assert item.idempotency_key == "event:root-event"
    assert item.correlation_id == EventId("root-event")
    assert item.causation_id is None
    assert build_default_event_registry().validate(item).event_type is EventType.BAR_CLOSE


def test_handler_failure_prevents_any_transition_commit_proposal_from_being_returned() -> None:
    committed: list[str] = []
    bus = EventBus(build_default_event_registry())
    bus.register_handler(
        HandlerRegistration(
            "first",
            frozenset({EventType.BAR_CLOSE}),
            0,
            lambda _: HandlerResult(
                "first",
                transitions=(StateTransitionProposal("transition-1", "TEST", {"value": 1}),),
            ),
        )
    )

    def fail(_: EventEnvelope) -> HandlerResult:
        raise RuntimeError("second handler failed")

    bus.register_handler(
        HandlerRegistration("second", frozenset({EventType.BAR_CLOSE}), 1, fail)
    )
    with pytest.raises(HandlerExecutionError):
        result = bus.dispatch(event())
        committed.extend(item.transition_id for item in result.handler_results[0].transitions)
    assert committed == []
    assert len(bus.ledger) == 0
