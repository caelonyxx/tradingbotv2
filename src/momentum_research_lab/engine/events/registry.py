"""Explicit event-to-payload registry with deterministic validation."""

from __future__ import annotations

from dataclasses import dataclass, fields, is_dataclass

from momentum_research_lab.domain.enums import EventType
from momentum_research_lab.domain.events import EVENT_ENVELOPE_SCHEMA_VERSION, EventEnvelope
from momentum_research_lab.engine.errors import EventSchemaError, UnsupportedEventError
from momentum_research_lab.engine.events.payloads import (
    DataQualityPayload,
    EntityReferencePayload,
    MarketDataReferencePayload,
    SimulatedFillPayload,
    OrderLifecyclePayload,
    OrderBatchReadyPayload,
    SystemPayload,
    TimerPayload,
)
from momentum_research_lab.infrastructure.serialization import canonical_json_bytes


@dataclass(frozen=True, slots=True)
class EventDefinition:
    event_type: EventType
    payload_type: type[object]
    schema_version: int
    producer_category: str
    required_fields: tuple[str, ...] = ()
    required_envelope_fields: tuple[str, ...] = (
        "barrier_ts_ns",
        "idempotency_key",
        "correlation_id",
    )
    serializer_id: str = "canonical-json-v1"

    def __post_init__(self) -> None:
        if not isinstance(self.event_type, EventType):
            raise TypeError("event_type must be an EventType")
        if not isinstance(self.payload_type, type) or not is_dataclass(self.payload_type):
            raise TypeError("payload_type must be a dataclass type")
        if not isinstance(self.producer_category, str) or not isinstance(self.serializer_id, str):
            raise TypeError("producer_category and serializer_id must be strings")
        if (
            isinstance(self.schema_version, bool)
            or not isinstance(self.schema_version, int)
            or self.schema_version < 1
        ):
            raise ValueError("event schema version must be a positive integer")
        if not self.producer_category.strip() or not self.serializer_id.strip():
            raise ValueError("producer_category and serializer_id must be nonempty")
        if any(
            not isinstance(field_name, str) or not field_name.strip()
            for field_name in self.required_fields
        ):
            raise ValueError("required field names must be nonempty strings")
        if len(self.required_fields) != len(set(self.required_fields)):
            raise ValueError("required field names must be unique")
        if any(
            not isinstance(name, str) or not name.strip() for name in self.required_envelope_fields
        ):
            raise ValueError("required envelope field names must be nonempty strings")
        if len(self.required_envelope_fields) != len(set(self.required_envelope_fields)):
            raise ValueError("required envelope field names must be unique")
        payload_field_names = {item.name for item in fields(self.payload_type)}
        envelope_field_names = {item.name for item in fields(EventEnvelope)}
        if not set(self.required_fields).issubset(payload_field_names):
            raise ValueError("required payload field is not defined by the payload schema")
        if not set(self.required_envelope_fields).issubset(envelope_field_names):
            raise ValueError("required envelope field is not defined by EventEnvelope")


class EventRegistry:
    def __init__(self) -> None:
        self._definitions: dict[EventType, EventDefinition] = {}

    def register(self, definition: EventDefinition) -> None:
        current = self._definitions.get(definition.event_type)
        if current is not None and current != definition:
            raise EventSchemaError(
                "conflicting event definition registration",
                context={"event_type": definition.event_type.value},
            )
        self._definitions[definition.event_type] = definition

    def definition(self, event_type: EventType) -> EventDefinition:
        if not isinstance(event_type, EventType):
            raise UnsupportedEventError("event type is not a registered EventType")
        try:
            return self._definitions[event_type]
        except KeyError as exc:
            raise UnsupportedEventError(
                "event type is not registered",
                context={"event_type": event_type.value},
            ) from exc

    def validate(self, event: EventEnvelope) -> EventDefinition:
        if not isinstance(event, EventEnvelope):
            raise TypeError("event must be an EventEnvelope")
        definition = self.definition(event.event_type)
        if event.schema_version != definition.schema_version:
            raise EventSchemaError(
                "unsupported event schema version",
                context={
                    "event_type": event.event_type.value,
                    "expected_version": definition.schema_version,
                    "actual_version": event.schema_version,
                },
            )
        if not isinstance(event.payload, definition.payload_type):
            raise EventSchemaError(
                "event payload does not match registered payload type",
                context={
                    "event_type": event.event_type.value,
                    "expected_payload_type": definition.payload_type.__name__,
                    "actual_payload_type": type(event.payload).__name__,
                },
            )
        if event.producer_category != definition.producer_category:
            raise EventSchemaError(
                "event producer category is not permitted for its event type",
                context={
                    "event_type": event.event_type.value,
                    "expected_producer_category": definition.producer_category,
                    "actual_producer_category": event.producer_category,
                },
            )
        missing_envelope_fields = [
            name for name in definition.required_envelope_fields if getattr(event, name) is None
        ]
        if missing_envelope_fields:
            raise EventSchemaError(
                "event envelope is missing required fields",
                context={
                    "event_type": event.event_type.value,
                    "missing_fields": missing_envelope_fields,
                },
            )
        missing_fields = [
            name for name in definition.required_fields if getattr(event.payload, name) is None
        ]
        if missing_fields:
            raise EventSchemaError(
                "event payload is missing required fields",
                context={"event_type": event.event_type.value, "missing_fields": missing_fields},
            )
        try:
            canonical_json_bytes(event)
        except Exception as exc:
            raise EventSchemaError(
                "event cannot be serialized by its registered serializer",
                context={
                    "event_type": event.event_type.value,
                    "serializer_id": definition.serializer_id,
                },
            ) from exc
        return definition

    def serialize(self, event: EventEnvelope) -> bytes:
        """Validate and serialize an envelope using the registered canonical serializer."""
        definition = self.validate(event)
        if definition.serializer_id != "canonical-json-v1":
            raise EventSchemaError(
                "registered event serializer is unavailable",
                context={"serializer_id": definition.serializer_id},
            )
        return canonical_json_bytes(event)

    @property
    def definitions(self) -> tuple[EventDefinition, ...]:
        ordered = sorted(self._definitions, key=lambda item: item.value)
        return tuple(self._definitions[key] for key in ordered)


def build_default_event_registry() -> EventRegistry:
    """Build the complete Stage 4 taxonomy without import-time registration."""
    registry = EventRegistry()
    definitions: list[EventDefinition] = []

    market_types = (
        EventType.BAR_AVAILABLE,
        EventType.BAR_OPEN,
        EventType.BAR_CLOSE,
        EventType.TRADE,
        EventType.BOOK_SNAPSHOT,
        EventType.BOOK_DELTA,
    )
    definitions.extend(
        EventDefinition(
            item,
            MarketDataReferencePayload,
            EVENT_ENVELOPE_SCHEMA_VERSION,
            "market-data",
            (
                "dataset_id",
                "dataset_revision_id",
                "instrument_id",
                "source_id",
                "source_record_id",
                "source_revision_id",
                "event_kind",
                "valid_from_ns",
            ),
            ("barrier_ts_ns", "available_at_ns", "idempotency_key", "correlation_id"),
        )
        for item in market_types
    )
    definitions.extend(
        EventDefinition(
            item,
            TimerPayload,
            EVENT_ENVELOPE_SCHEMA_VERSION,
            "timer",
            ("timer_id", "scheduled_at_ns"),
        )
        for item in (EventType.TIMER_FIRED, EventType.SCHEDULED_TASK_READY)
    )
    definitions.extend(
        EventDefinition(
            item,
            DataQualityPayload,
            EVENT_ENVELOPE_SCHEMA_VERSION,
            "data-quality",
            ("anomaly_code", "severity", "description"),
        )
        for item in (
            EventType.DATA_GAP,
            EventType.INVALID_OBSERVATION,
            EventType.DUPLICATE_OBSERVATION,
            EventType.STALE_DATA,
            EventType.CLOCK_ANOMALY,
            EventType.SEQUENCE_GAP,
        )
    )
    reference_types = (
        EventType.FEATURE_UPDATED,
        EventType.FEATURE_INVALIDATED,
        EventType.SIGNAL_GENERATED,
        EventType.TARGET_PORTFOLIO_PROPOSED,
        EventType.TARGET_ACCEPTED,
        EventType.TARGET_REJECTED,
        EventType.PORTFOLIO_UPDATED,
        EventType.POSITION_CHANGED,
        EventType.CASH_UPDATED,
        EventType.VALUATION_UPDATED,
        EventType.ORDER_CREATED,
        EventType.ORDER_ACKNOWLEDGED,
        EventType.ORDER_PARTIALLY_FILLED,
        EventType.ORDER_FILLED,
        EventType.ORDER_CANCELED,
        EventType.ORDER_REJECTED,
        EventType.CANCEL_REJECTED,
    )
    definitions.append(
        EventDefinition(
            EventType.SIMULATED_FILL_RECORDED,
            SimulatedFillPayload,
            EVENT_ENVELOPE_SCHEMA_VERSION,
            "oms",
            (
                "order_id",
                "fill_id",
                "idempotency_key",
                "instrument_id",
                "side",
                "fill_quantity",
                "fill_price",
                "reference_price",
                "commission",
                "commission_currency",
                "execution_timestamp_ns",
                "market_data_event_id",
                "execution_model_id",
                "execution_model_version",
                "dataset_revision_id",
                "liquidity_flag",
            ),
        )
    )

    lifecycle_types = (
        EventType.ORDER_CANCEL_REQUESTED,
        EventType.ORDER_REPLACE_REQUESTED,
        EventType.ORDER_REPLACED,
        EventType.ORDER_REPLACE_REJECTED,
        EventType.ORDER_EXPIRED,
        EventType.OMS_ORDER_SUBMITTED,
        EventType.OMS_ORDER_ACKNOWLEDGED,
        EventType.OMS_ORDER_CANCEL_ACKNOWLEDGED,
        EventType.OMS_ORDER_REJECTED,
        EventType.OMS_ORDER_ORPHANED,
        EventType.OMS_ORDER_UNKNOWN,
        EventType.OMS_ORDER_RECONCILED,
    )
    definitions.extend(
        EventDefinition(
            item,
            OrderLifecyclePayload,
            EVENT_ENVELOPE_SCHEMA_VERSION,
            "oms",
            ("order_id", "idempotency_key"),
        )
        for item in lifecycle_types
    )
    definitions.append(
        EventDefinition(
            EventType.OMS_BUY_BATCH_READY,
            OrderBatchReadyPayload,
            EVENT_ENVELOPE_SCHEMA_VERSION,
            "oms",
            ("batch_id", "idempotency_key", "execution_timestamp_ns"),
        )
    )
    definitions.extend(
        EventDefinition(
            item,
            EntityReferencePayload,
            EVENT_ENVELOPE_SCHEMA_VERSION,
            "domain-reference",
            ("entity_id",),
        )
        for item in reference_types
    )
    definitions.extend(
        EventDefinition(
            item,
            SystemPayload,
            EVENT_ENVELOPE_SCHEMA_VERSION,
            "system",
            ("action",),
        )
        for item in (
            EventType.CONFIG_CHANGED,
            EventType.CHECKPOINT_CREATED,
            EventType.REPLAY_STARTED,
            EventType.REPLAY_COMPLETED,
            EventType.REPLAY_INTERRUPTED,
            EventType.RISK_STATE_CHANGED,
        )
    )
    for definition in definitions:
        registry.register(definition)
    return registry
