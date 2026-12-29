from __future__ import annotations

from dataclasses import dataclass, replace

import pytest

from momentum_research_lab.domain.enums import EventType
from momentum_research_lab.domain.events import EVENT_ENVELOPE_SCHEMA_VERSION, EventEnvelope
from momentum_research_lab.domain.identifiers import (
    DatasetId,
    DatasetRevisionId,
    EventId,
    InstrumentId,
    SourceId,
)
from momentum_research_lab.domain.primitives import TimestampNs
from momentum_research_lab.engine.errors import (
    EventSchemaError,
    HandlerExecutionError,
    IdempotencyConflictError,
    InvalidDerivedEventError,
    UnsupportedEventError,
)
from momentum_research_lab.engine.events import (
    DataQualityPayload,
    DispatchResult,
    DispatchStatus,
    DuplicateReason,
    EntityReferencePayload,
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
    TimerPayload,
    build_default_event_registry,
    derived_event_id,
    market_data_event_id,
)
from momentum_research_lab.engine.events.payloads import (
    OrderBatchReadyPayload,
    OrderLifecyclePayload,
    SimulatedFillPayload,
)
from momentum_research_lab.infrastructure.hashing import sha256_canonical

SOURCE = SourceId("edge-test-source")
INSTRUMENT = InstrumentId("BINANCE:ETHUSDT")


def market_payload() -> MarketDataReferencePayload:
    return MarketDataReferencePayload(
        DatasetId("edge-dataset"),
        DatasetRevisionId("edge-dataset-revision"),
        INSTRUMENT,
        SOURCE,
        "record-1",
        "source-revision-1",
        "BAR_CLOSE",
        TimestampNs(10),
        TimestampNs(20),
    )


def make_event(
    event_id: str,
    event_type: EventType,
    payload: object,
    producer_category: str,
) -> EventEnvelope:
    return EventEnvelope(
        EventId(event_id),
        event_type,
        SOURCE,
        TimestampNs(30),
        EVENT_ENVELOPE_SCHEMA_VERSION,
        payload,
        available_at_ns=TimestampNs(25),
        barrier_ts_ns=TimestampNs(25),
        producer_category=producer_category,
    )


def test_payload_contracts_reject_invalid_required_values() -> None:
    base = market_payload()
    with pytest.raises(ValueError, match="source record"):
        MarketDataReferencePayload(
            base.dataset_id,
            base.dataset_revision_id,
            base.instrument_id,
            base.source_id,
            "",
            base.source_revision_id,
            base.event_kind,
            base.valid_from_ns,
        )
    with pytest.raises(ValueError, match="source record"):
        MarketDataReferencePayload(
            base.dataset_id,
            base.dataset_revision_id,
            base.instrument_id,
            base.source_id,
            base.source_record_id,
            "",
            base.event_kind,
            base.valid_from_ns,
        )
    with pytest.raises(ValueError, match="event kind"):
        MarketDataReferencePayload(
            base.dataset_id,
            base.dataset_revision_id,
            base.instrument_id,
            base.source_id,
            base.source_record_id,
            base.source_revision_id,
            "",
            base.valid_from_ns,
        )
    with pytest.raises(ValueError, match="valid-to"):
        MarketDataReferencePayload(
            base.dataset_id,
            base.dataset_revision_id,
            base.instrument_id,
            base.source_id,
            base.source_record_id,
            base.source_revision_id,
            base.event_kind,
            base.valid_from_ns,
            base.valid_from_ns,
        )

    assert TimerPayload("timer-1", TimestampNs(10), 0).timer_id == "timer-1"
    with pytest.raises(ValueError, match="timer_id"):
        TimerPayload("", TimestampNs(10))
    with pytest.raises(ValueError, match="recurrence_index"):
        TimerPayload("timer-1", TimestampNs(10), -1)
    with pytest.raises(ValueError, match="recurrence_index"):
        TimerPayload("timer-1", TimestampNs(10), True)  # type: ignore[arg-type]

    assert DataQualityPayload("GAP", "WARN", "gap found").anomaly_code == "GAP"
    with pytest.raises(ValueError, match="anomaly code"):
        DataQualityPayload("", "WARN", "gap found")
    with pytest.raises(ValueError, match="description"):
        DataQualityPayload("GAP", "WARN", "")

    assert EntityReferencePayload("feature-1", "rev-1").entity_id == "feature-1"
    with pytest.raises(ValueError, match="entity_id"):
        EntityReferencePayload("")
    with pytest.raises(ValueError, match="revision_id"):
        EntityReferencePayload("feature-1", "")
    assert SystemPayload("checkpoint").action == "checkpoint"
    with pytest.raises(ValueError, match="action"):
        SystemPayload("")


def test_handler_registration_validates_all_configuration_fields() -> None:
    def callback(_: EventEnvelope) -> HandlerResult:
        return HandlerResult("handler")

    with pytest.raises(ValueError, match="handler_id"):
        HandlerRegistration("", frozenset({EventType.BAR_CLOSE}), 0, callback)
    with pytest.raises(ValueError, match="subscribe"):
        HandlerRegistration("handler", frozenset(), 0, callback)
    with pytest.raises(TypeError, match="EventType"):
        HandlerRegistration(
            "handler",
            frozenset({"BAR_CLOSE"}),
            0,
            callback,
        )  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="priority"):
        HandlerRegistration("handler", frozenset({EventType.BAR_CLOSE}), True, callback)
    with pytest.raises(TypeError, match="callable"):
        HandlerRegistration(
            "handler",
            frozenset({EventType.BAR_CLOSE}),
            0,
            None,
        )  # type: ignore[arg-type]


def test_identity_helpers_reject_missing_identity_parts() -> None:
    with pytest.raises(ValueError, match="identity inputs"):
        market_data_event_id(
            source_id=SOURCE,
            instrument_id=INSTRUMENT,
            interval="",
            source_record_id="record",
            source_revision_id="revision",
        )
    with pytest.raises(ValueError, match="handler_id"):
        derived_event_id(
            parent_event_id=EventId("parent"),
            handler_id="",
            derived_ordinal=0,
            event_type=EventType.REPLAY_STARTED,
        )
    with pytest.raises(ValueError, match="derived_ordinal"):
        derived_event_id(
            parent_event_id=EventId("parent"),
            handler_id="handler",
            derived_ordinal=-1,
            event_type=EventType.REPLAY_STARTED,
        )


def test_idempotency_snapshot_and_ledger_reject_invalid_state() -> None:
    with pytest.raises(ValueError, match="schema version"):
        IdempotencySnapshot(2, ())
    with pytest.raises(ValueError, match="event IDs"):
        IdempotencySnapshot(1, (("", None, "a" * 64),))
    with pytest.raises(ValueError, match="keys"):
        IdempotencySnapshot(1, (("event", " ", "a" * 64),))
    with pytest.raises(ValueError, match="SHA-256"):
        IdempotencySnapshot(1, (("event", None, "bad"),))
    with pytest.raises(ValueError, match="positive integer"):
        IdempotencyLedger(max_entries=0)
    with pytest.raises(ValueError, match="exceeds configured"):
        IdempotencyLedger(
            max_entries=1,
            snapshot=IdempotencySnapshot(
                1,
                (
                    ("event-1", None, "a" * 64),
                    ("event-2", None, "b" * 64),
                ),
            ),
        )

    ledger = IdempotencyLedger()
    with pytest.raises(ValueError, match="no pending"):
        ledger.commit(EventId("missing"))
    ledger.mark_applied(EventId("event"), None, "a" * 64)
    with pytest.raises(ValueError, match="duplicate event"):
        ledger.mark_applied(EventId("event"), None, "a" * 64)
    ledger.abort(EventId("not-pending"))


def test_idempotency_ledger_detects_conflicting_pending_and_committed_keys() -> None:
    ledger = IdempotencyLedger()
    first_digest = sha256_canonical({"value": 1})
    other_digest = sha256_canonical({"value": 2})
    assert ledger.begin(EventId("pending"), "pending-key", first_digest) is None
    with pytest.raises(IdempotencyConflictError, match="pending event ID"):
        ledger.begin(EventId("pending"), "pending-key", other_digest)
    with pytest.raises(IdempotencyConflictError, match="pending idempotency key"):
        ledger.begin(EventId("pending-2"), "pending-key", other_digest)
    ledger.abort(EventId("pending"))
    ledger.mark_applied(EventId("committed"), "committed-key", first_digest)
    with pytest.raises(IdempotencyConflictError, match="event ID"):
        ledger.begin(EventId("committed"), "other-key", other_digest)
    with pytest.raises(IdempotencyConflictError, match="idempotency key"):
        ledger.begin(EventId("committed-2"), "committed-key", other_digest)


def test_event_definition_rejects_invalid_schema_contracts() -> None:
    with pytest.raises(TypeError, match="EventType"):
        EventDefinition("BAR_CLOSE", MarketDataReferencePayload, 2, "market-data")
    with pytest.raises(TypeError, match="payload_type"):
        EventDefinition(EventType.BAR_CLOSE, "not-a-type", 2, "market-data")
    with pytest.raises(TypeError, match="producer_category"):
        EventDefinition(EventType.BAR_CLOSE, MarketDataReferencePayload, 2, None)
    with pytest.raises(ValueError, match="schema version"):
        EventDefinition(EventType.BAR_CLOSE, MarketDataReferencePayload, True, "market-data")
    with pytest.raises(ValueError, match="nonempty"):
        EventDefinition(EventType.BAR_CLOSE, MarketDataReferencePayload, 2, "")
    with pytest.raises(ValueError, match="field names"):
        EventDefinition(EventType.BAR_CLOSE, MarketDataReferencePayload, 2, "market-data", (1,))
    with pytest.raises(ValueError, match="unique"):
        EventDefinition(
            EventType.BAR_CLOSE,
            MarketDataReferencePayload,
            2,
            "market-data",
            ("source_id", "source_id"),
        )


@dataclass(frozen=True, slots=True)
class UnserializablePayload:
    value: object


def test_event_registry_rejects_unserializable_payload_and_invalid_inputs() -> None:
    registry = EventRegistry()
    registry.register(
        EventDefinition(
            EventType.BAR_CLOSE,
            UnserializablePayload,
            EVENT_ENVELOPE_SCHEMA_VERSION,
            "market-data",
        )
    )
    event = make_event(
        "unserializable",
        EventType.BAR_CLOSE,
        UnserializablePayload(object()),
        "market-data",
    )
    with pytest.raises(EventSchemaError, match="cannot be serialized"):
        registry.validate(event)
    with pytest.raises(TypeError, match="EventEnvelope"):
        registry.validate(object())  # type: ignore[arg-type]
    with pytest.raises(UnsupportedEventError):
        registry.definition("BAR_CLOSE")  # type: ignore[arg-type]


def test_dispatcher_rejects_bad_handler_results_and_duplicate_transition_ids() -> None:
    bus = EventBus(build_default_event_registry())
    bus.register_handler(
        HandlerRegistration(
            "wrong-result",
            frozenset({EventType.BAR_CLOSE}),
            0,
            lambda _: HandlerResult("other-handler"),
        )
    )
    with pytest.raises(HandlerExecutionError, match="result identity"):
        bus.dispatch(
            make_event("wrong-result", EventType.BAR_CLOSE, market_payload(), "market-data")
        )

    bus = EventBus(build_default_event_registry())
    proposal = StateTransitionProposal("same-transition", "UPDATE", {"x": 1})
    bus.register_handler(
        HandlerRegistration(
            "first",
            frozenset({EventType.BAR_CLOSE}),
            0,
            lambda _: HandlerResult("first", transitions=(proposal,)),
        )
    )
    bus.register_handler(
        HandlerRegistration(
            "second",
            frozenset({EventType.BAR_CLOSE}),
            1,
            lambda _: HandlerResult("second", transitions=(proposal,)),
        )
    )
    with pytest.raises(HandlerExecutionError, match="duplicate transition"):
        bus.dispatch(
            make_event("duplicate-transition", EventType.BAR_CLOSE, market_payload(), "market-data")
        )


def test_dispatcher_rejects_unregistered_derived_payload_and_invalid_commit_status() -> None:
    parent = make_event("parent", EventType.BAR_CLOSE, market_payload(), "market-data")
    child = EventEnvelope(
        EventId("invalid-child"),
        EventType.BAR_CLOSE,
        SOURCE,
        TimestampNs(30),
        EVENT_ENVELOPE_SCHEMA_VERSION,
        SystemPayload("wrong-payload"),
        available_at_ns=TimestampNs(25),
        barrier_ts_ns=TimestampNs(25),
        correlation_id=parent.event_id,
        causation_id=parent.event_id,
        producer_category="market-data",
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
    with pytest.raises(InvalidDerivedEventError, match="invalid derived"):
        bus.dispatch(parent)
    duplicate = DispatchResult(
        EventId("duplicate"), DispatchStatus.DUPLICATE, duplicate_reason=DuplicateReason.EVENT_ID
    )
    with pytest.raises(ValueError, match="prepared dispatch"):
        bus.commit(duplicate)
    with pytest.raises(ValueError, match="prepared dispatch"):
        bus.abort(duplicate)


def test_dispatcher_commit_and_abort_require_pending_reservation() -> None:
    bus = EventBus(build_default_event_registry())
    prepared = DispatchResult(EventId("not-pending"), DispatchStatus.PREPARED)
    with pytest.raises(ValueError, match="no pending"):
        bus.commit(prepared)
    bus.abort(prepared)


def test_event_definition_rejects_invalid_required_envelope_fields_and_serializer() -> None:
    with pytest.raises(TypeError, match="serializer_id"):
        EventDefinition(
            EventType.BAR_CLOSE,
            MarketDataReferencePayload,
            EVENT_ENVELOPE_SCHEMA_VERSION,
            "market-data",
            serializer_id=None,  # type: ignore[arg-type]
        )
    with pytest.raises(ValueError, match="nonempty"):
        EventDefinition(
            EventType.BAR_CLOSE,
            MarketDataReferencePayload,
            EVENT_ENVELOPE_SCHEMA_VERSION,
            "market-data",
            serializer_id="",
        )
    with pytest.raises(ValueError, match="envelope field names"):
        EventDefinition(
            EventType.BAR_CLOSE,
            MarketDataReferencePayload,
            EVENT_ENVELOPE_SCHEMA_VERSION,
            "market-data",
            required_envelope_fields=("",),
        )
    with pytest.raises(ValueError, match="unique"):
        EventDefinition(
            EventType.BAR_CLOSE,
            MarketDataReferencePayload,
            EVENT_ENVELOPE_SCHEMA_VERSION,
            "market-data",
            required_envelope_fields=("barrier_ts_ns", "barrier_ts_ns"),
        )
    with pytest.raises(ValueError, match="unique"):
        EventDefinition(
            EventType.BAR_CLOSE,
            MarketDataReferencePayload,
            EVENT_ENVELOPE_SCHEMA_VERSION,
            "market-data",
            ("source_id", "source_id"),
        )


def test_registry_rejects_duplicate_snapshot_event_ids() -> None:
    with pytest.raises(ValueError, match="duplicate identities"):
        IdempotencySnapshot(
            1,
            (("same", None, "a" * 64), ("same", None, "b" * 64)),
        )


def test_result_contracts_reject_invalid_transition_and_dispatch_results() -> None:
    with pytest.raises(ValueError, match="transition identity"):
        StateTransitionProposal("", "UPDATE", None)
    with pytest.raises(ValueError, match="transition identity"):
        StateTransitionProposal("id", "", None)
    with pytest.raises(ValueError, match="handler_id"):
        HandlerResult("")
    proposal = StateTransitionProposal("duplicate", "UPDATE", None)
    with pytest.raises(ValueError, match="transition IDs"):
        HandlerResult("handler", transitions=(proposal, proposal))
    with pytest.raises(ValueError, match="duplicate dispatch result"):
        DispatchResult(EventId("duplicate-result"), DispatchStatus.DUPLICATE)
    with pytest.raises(ValueError, match="prepared dispatch"):
        DispatchResult(
            EventId("prepared-result"),
            DispatchStatus.PREPARED,
            duplicate_reason=DuplicateReason.EVENT_ID,
        )


def test_data_quality_payload_requires_severity() -> None:
    with pytest.raises(ValueError, match="anomaly code"):
        DataQualityPayload("GAP", "", "gap found")


def test_derived_event_ids_must_be_unique_across_handlers() -> None:
    parent = make_event(
        "parent-duplicate-child", EventType.BAR_CLOSE, market_payload(), "market-data"
    )
    child = make_event(
        "child-duplicate", EventType.REPLAY_STARTED, SystemPayload("replay"), "system"
    )
    child = EventEnvelope(
        child.event_id,
        child.event_type,
        child.source_id,
        child.ingest_ts_ns,
        child.schema_version,
        child.payload,
        available_at_ns=child.available_at_ns,
        barrier_ts_ns=child.barrier_ts_ns,
        correlation_id=parent.event_id,
        causation_id=parent.event_id,
        producer_category="system",
    )
    bus = EventBus(build_default_event_registry())
    for handler_id in ("first-child", "second-child"):
        bus.register_handler(
            HandlerRegistration(
                handler_id,
                frozenset({EventType.BAR_CLOSE}),
                0 if handler_id == "first-child" else 1,
                lambda _, identity=handler_id: HandlerResult(identity, derived_events=(child,)),
            )
        )
    with pytest.raises(InvalidDerivedEventError, match="causal links"):
        bus.dispatch(parent)


def test_event_bus_commit_rejects_result_without_pending_dispatch() -> None:
    bus = EventBus(build_default_event_registry())
    result = DispatchResult(EventId("not-pending"), DispatchStatus.PREPARED)
    with pytest.raises(ValueError, match="no pending"):
        bus.commit(result)


def test_registry_rejects_invalid_event_definition_input_types() -> None:
    with pytest.raises(UnsupportedEventError):
        EventRegistry().definition("BAR_CLOSE")  # type: ignore[arg-type]


def test_event_envelope_rejects_invalid_types_and_timestamp_relationships() -> None:
    base = make_event("envelope-base", EventType.BAR_CLOSE, market_payload(), "market-data")
    with pytest.raises(TypeError, match="event_id"):
        replace(base, event_id="bad")  # type: ignore[arg-type]
    with pytest.raises(TypeError, match="event_type"):
        replace(base, event_type="BAR_CLOSE")  # type: ignore[arg-type]
    with pytest.raises(TypeError, match="source_id"):
        replace(base, source_id="source")  # type: ignore[arg-type]
    with pytest.raises(TypeError, match="ingest_ts_ns"):
        replace(base, ingest_ts_ns=30)  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="schema version"):
        replace(base, schema_version=0)
    with pytest.raises(ValueError, match="schema version"):
        replace(base, schema_version=True)
    with pytest.raises(TypeError, match="exchange_ts_ns"):
        replace(base, exchange_ts_ns=10)  # type: ignore[arg-type]
    with pytest.raises(TypeError, match="correlation_id"):
        replace(base, correlation_id="correlation")  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="source_sequence"):
        replace(base, source_sequence=1.5)  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="source_priority"):
        replace(base, source_priority=True)
    with pytest.raises(ValueError, match="receive timestamp"):
        replace(
            base,
            exchange_ts_ns=TimestampNs(20),
            recv_ts_ns=TimestampNs(19),
            ingest_ts_ns=TimestampNs(30),
        )
    with pytest.raises(ValueError, match="ingestion timestamp"):
        replace(
            base,
            exchange_ts_ns=TimestampNs(20),
            recv_ts_ns=TimestampNs(25),
            ingest_ts_ns=TimestampNs(24),
        )
    with pytest.raises(ValueError, match="barrier"):
        replace(base, available_at_ns=TimestampNs(26), barrier_ts_ns=TimestampNs(25))
    with pytest.raises(ValueError, match="idempotency_key"):
        replace(base, idempotency_key=" ")
    with pytest.raises(ValueError, match="producer_category"):
        replace(base, producer_category=" ")


def test_event_definition_rejects_fields_not_present_in_registered_schemas() -> None:
    with pytest.raises(ValueError, match="not defined by the payload schema"):
        EventDefinition(
            EventType.BAR_CLOSE,
            MarketDataReferencePayload,
            EVENT_ENVELOPE_SCHEMA_VERSION,
            "market-data",
            ("not_a_payload_field",),
        )
    with pytest.raises(ValueError, match="not defined by EventEnvelope"):
        EventDefinition(
            EventType.BAR_CLOSE,
            MarketDataReferencePayload,
            EVENT_ENVELOPE_SCHEMA_VERSION,
            "market-data",
            required_envelope_fields=("not_an_envelope_field",),
        )


def test_simulated_fill_payload_validates_identity_numeric_and_timestamp_fields() -> None:
    payload = SimulatedFillPayload(
        "order-1",
        "fill-1",
        "a" * 64,
        "BTC-USDT",
        "BUY",
        "1",
        "100",
        "100",
        "0.1",
        "USDT",
        20,
        "market-event-1",
        "NEXT_OPEN",
        "1.0.0",
        "revision-1",
        "MAKER",
    )
    assert payload.idempotency_key == "a" * 64
    for field in (
        "order_id",
        "fill_id",
        "idempotency_key",
        "instrument_id",
        "side",
        "commission_currency",
        "market_data_event_id",
        "execution_model_id",
        "execution_model_version",
        "dataset_revision_id",
        "liquidity_flag",
    ):
        with pytest.raises(ValueError, match=f"{field} must be nonempty"):
            replace(payload, **{field: ""})
    for field in ("fill_quantity", "fill_price", "reference_price", "commission"):
        with pytest.raises(ValueError, match="valid Decimal string"):
            replace(payload, **{field: "not-a-number"})
        with pytest.raises(ValueError, match="must be finite"):
            replace(payload, **{field: "NaN"})
    with pytest.raises(ValueError, match="fill_quantity must be positive"):
        replace(payload, fill_quantity="0")
    with pytest.raises(ValueError, match="fill_price must be positive"):
        replace(payload, fill_price="0")
    with pytest.raises(ValueError, match="reference_price must be positive"):
        replace(payload, reference_price="0")
    with pytest.raises(ValueError, match="commission must be nonnegative"):
        replace(payload, commission="-0.1")
    for timestamp in (True, -1, 1.5):
        with pytest.raises(ValueError, match="execution timestamp"):
            replace(payload, execution_timestamp_ns=timestamp)


def test_order_lifecycle_payload_validates_all_optional_fields() -> None:
    payload = OrderLifecyclePayload(
        "order-1", "idempotency-1", "client-1", "1", "0.5", 1, "REJECTED", "reason"
    )
    assert payload.order_id == "order-1"
    with pytest.raises(ValueError, match="identities must be nonempty"):
        OrderLifecyclePayload("", "key")
    with pytest.raises(ValueError, match="identities must be nonempty"):
        OrderLifecyclePayload("order", "")
    for field in ("client_order_id", "rejection_code", "reason"):
        with pytest.raises(ValueError, match=f"{field} must be nonempty"):
            replace(payload, **{field: ""})
    for field in ("accepted_quantity", "requested_leaves_quantity"):
        with pytest.raises(ValueError, match="valid Decimal string"):
            replace(payload, **{field: "bad"})
        with pytest.raises(ValueError, match="finite and positive"):
            replace(payload, **{field: "NaN"})
        with pytest.raises(ValueError, match="finite and positive"):
            replace(payload, **{field: "0"})
    for sequence in (True, 0, -1, 1.5):
        with pytest.raises(ValueError, match="positive integer"):
            replace(payload, replacement_sequence=sequence)


def test_order_batch_ready_payload_validates_identity_and_timestamp() -> None:
    payload = OrderBatchReadyPayload("batch-1", "batch-key", 20)
    assert payload.execution_timestamp_ns == 20
    with pytest.raises(ValueError, match="identity and idempotency"):
        OrderBatchReadyPayload("", "key", 20)
    with pytest.raises(ValueError, match="identity and idempotency"):
        OrderBatchReadyPayload("batch", "", 20)
    for timestamp in (True, -1, 1.5):
        with pytest.raises(ValueError, match="timestamp must be nonnegative"):
            OrderBatchReadyPayload("batch", "key", timestamp)
