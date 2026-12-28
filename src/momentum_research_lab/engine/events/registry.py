"""Explicit event-to-payload registry with deterministic validation."""

from __future__ import annotations

from dataclasses import dataclass

from momentum_research_lab.domain.enums import EventType
from momentum_research_lab.domain.events import EventEnvelope
from momentum_research_lab.engine.errors import EventSchemaError, UnsupportedEventError
from momentum_research_lab.engine.events.payloads import (
    DataQualityPayload,
    EntityReferencePayload,
    MarketDataReferencePayload,
    SystemPayload,
    TimerPayload,
)


@dataclass(frozen=True, slots=True)
class EventDefinition:
    event_type: EventType
    payload_type: type[object]
    schema_version: int
    producer_category: str

    def __post_init__(self) -> None:
        if (
            isinstance(self.schema_version, bool)
            or not isinstance(self.schema_version, int)
            or self.schema_version < 1
        ):
            raise ValueError("event schema version must be a positive integer")
        if not self.producer_category.strip():
            raise ValueError("producer_category must be nonempty")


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
        try:
            return self._definitions[event_type]
        except KeyError as exc:
            raise UnsupportedEventError(
                "event type is not registered",
                context={"event_type": event_type.value},
            ) from exc

    def validate(self, event: EventEnvelope) -> EventDefinition:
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
        return definition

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
        EventDefinition(item, MarketDataReferencePayload, 1, "market-data")
        for item in market_types
    )
    definitions.extend(
        EventDefinition(item, TimerPayload, 1, "timer")
        for item in (EventType.TIMER_FIRED, EventType.SCHEDULED_TASK_READY)
    )
    definitions.extend(
        EventDefinition(item, DataQualityPayload, 1, "data-quality")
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
    definitions.extend(
        EventDefinition(item, EntityReferencePayload, 1, "domain-reference")
        for item in reference_types
    )
    definitions.extend(
        EventDefinition(item, SystemPayload, 1, "system")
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
