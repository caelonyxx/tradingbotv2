"""Typed Stage 5 feature events and explicit event-registry extension."""

from collections.abc import Callable
from dataclasses import dataclass

from momentum_research_lab.domain.enums import EventType
from momentum_research_lab.domain.events import EVENT_ENVELOPE_SCHEMA_VERSION, EventEnvelope
from momentum_research_lab.domain.identifiers import EventId, InstrumentId, SourceId
from momentum_research_lab.domain.primitives import TimestampNs
from momentum_research_lab.engine.events.identifiers import derived_event_id, event_idempotency_key
from momentum_research_lab.engine.events.registry import (
    EventDefinition,
    EventRegistry,
    build_default_event_registry,
)
from momentum_research_lab.features.identifiers import FeatureId
from momentum_research_lab.features.orchestration import FeatureBatch
from momentum_research_lab.features.results import FeatureResult
from momentum_research_lab.features.validity import FeatureValidityStatus


@dataclass(frozen=True, slots=True)
class FeatureUpdatedPayload:
    feature_result_id: str
    feature_id: FeatureId
    feature_version: str
    instrument_id: InstrumentId
    observation_ts_ns: TimestampNs
    available_at_ns: TimestampNs
    validity_status: FeatureValidityStatus
    lineage_digest: str
    causation_id: EventId

    def __post_init__(self) -> None:
        if not self.feature_result_id.strip() or not self.feature_version.strip():
            raise ValueError("feature result ID and version must be nonempty")
        if self.available_at_ns.value < self.observation_ts_ns.value:
            raise ValueError("feature availability cannot precede its observation")
        if len(self.lineage_digest) != 64 or any(
            char not in "0123456789abcdef" for char in self.lineage_digest
        ):
            raise ValueError("lineage digest must be lowercase SHA-256")


@dataclass(frozen=True, slots=True)
class FeatureInvalidatedPayload:
    feature_id: FeatureId
    instrument_id: InstrumentId
    affected_observation_ts_ns: TimestampNs
    invalidation_reason: str
    source_event_id: EventId
    dependency_reference: str

    def __post_init__(self) -> None:
        if not self.invalidation_reason.strip() or not self.dependency_reference.strip():
            raise ValueError("feature invalidation reason and dependency reference are required")


def build_stage5_event_registry() -> EventRegistry:
    """Build Stage 4 event definitions with Stage 5's typed feature payloads."""
    base = build_default_event_registry()
    registry = EventRegistry()
    for definition in base.definitions:
        if definition.event_type not in (EventType.FEATURE_UPDATED, EventType.FEATURE_INVALIDATED):
            registry.register(definition)
    registry.register(
        EventDefinition(
            EventType.FEATURE_UPDATED,
            FeatureUpdatedPayload,
            EVENT_ENVELOPE_SCHEMA_VERSION,
            "feature-engine",
            (
                "feature_result_id",
                "feature_id",
                "feature_version",
                "instrument_id",
                "observation_ts_ns",
                "available_at_ns",
                "validity_status",
                "lineage_digest",
                "causation_id",
            ),
        )
    )
    registry.register(
        EventDefinition(
            EventType.FEATURE_INVALIDATED,
            FeatureInvalidatedPayload,
            EVENT_ENVELOPE_SCHEMA_VERSION,
            "feature-engine",
            (
                "feature_id",
                "instrument_id",
                "affected_observation_ts_ns",
                "invalidation_reason",
                "source_event_id",
                "dependency_reference",
            ),
        )
    )
    return registry


def feature_updated_event(
    result: FeatureResult,
    *,
    parent_event: EventEnvelope,
    computed_at_ns: TimestampNs,
    derived_ordinal: int,
) -> EventEnvelope:
    """Create a typed, causally linked FEATURE_UPDATED derived event."""
    payload = FeatureUpdatedPayload(
        result.feature_result_id,
        result.feature_id,
        result.feature_version,
        result.instrument_id,
        result.observation_ts_ns,
        result.available_at_ns,
        result.validity.status,
        result.lineage_digest,
        parent_event.event_id,
    )
    event_id = derived_event_id(
        parent_event_id=parent_event.event_id,
        handler_id="stage5.feature-orchestrator",
        derived_ordinal=derived_ordinal,
        event_type=EventType.FEATURE_UPDATED,
    )
    return EventEnvelope(
        event_id=event_id,
        event_type=EventType.FEATURE_UPDATED,
        source_id=SourceId("feature-engine"),
        ingest_ts_ns=computed_at_ns,
        schema_version=EVENT_ENVELOPE_SCHEMA_VERSION,
        payload=payload,
        exchange_ts_ns=result.observation_ts_ns,
        available_at_ns=result.available_at_ns,
        barrier_ts_ns=computed_at_ns,
        derived_event_ordinal=derived_ordinal,
        idempotency_key=event_idempotency_key(event_id),
        correlation_id=parent_event.correlation_id or parent_event.event_id,
        causation_id=parent_event.event_id,
        producer_category="feature-engine",
    )


def feature_invalidated_event(
    *,
    feature_id: FeatureId,
    instrument_id: InstrumentId,
    affected_observation_ts_ns: TimestampNs,
    invalidation_reason: str,
    dependency_reference: str,
    parent_event: EventEnvelope,
    computed_at_ns: TimestampNs,
    derived_ordinal: int,
) -> EventEnvelope:
    """Create a typed, causally linked FEATURE_INVALIDATED derived event."""
    payload = FeatureInvalidatedPayload(
        feature_id,
        instrument_id,
        affected_observation_ts_ns,
        invalidation_reason,
        parent_event.event_id,
        dependency_reference,
    )
    event_id = derived_event_id(
        parent_event_id=parent_event.event_id,
        handler_id="stage5.feature-orchestrator",
        derived_ordinal=derived_ordinal,
        event_type=EventType.FEATURE_INVALIDATED,
    )
    return EventEnvelope(
        event_id=event_id,
        event_type=EventType.FEATURE_INVALIDATED,
        source_id=SourceId("feature-engine"),
        ingest_ts_ns=computed_at_ns,
        schema_version=EVENT_ENVELOPE_SCHEMA_VERSION,
        payload=payload,
        exchange_ts_ns=affected_observation_ts_ns,
        available_at_ns=computed_at_ns,
        barrier_ts_ns=computed_at_ns,
        derived_event_ordinal=derived_ordinal,
        idempotency_key=event_idempotency_key(event_id),
        correlation_id=parent_event.correlation_id,
        causation_id=parent_event.event_id,
        producer_category="feature-engine",
    )


def publish_feature_batch(
    batch: FeatureBatch,
    *,
    parent_event: EventEnvelope,
    computed_at_ns: TimestampNs,
    publish: Callable[[EventEnvelope], None],
) -> tuple[EventEnvelope, ...]:
    """Publish result events and explicit invalidations in deterministic order."""
    if batch.event_id != parent_event.event_id:
        raise ValueError("feature batch event ID does not match its parent event")
    emitted: list[EventEnvelope] = []
    for index, result in enumerate(batch.results):
        updated = feature_updated_event(
            result,
            parent_event=parent_event,
            computed_at_ns=computed_at_ns,
            derived_ordinal=2 * index,
        )
        publish(updated)
        emitted.append(updated)
        if result.validity.status not in (
            FeatureValidityStatus.VALID,
            FeatureValidityStatus.WARMING_UP,
        ):
            reason = result.validity.reason or result.validity.reason_code or "feature invalidated"
            invalidated = feature_invalidated_event(
                feature_id=result.feature_id,
                instrument_id=result.instrument_id,
                affected_observation_ts_ns=result.observation_ts_ns,
                invalidation_reason=reason,
                dependency_reference=f"{result.feature_id}@{result.feature_version}",
                parent_event=parent_event,
                computed_at_ns=computed_at_ns,
                derived_ordinal=2 * index + 1,
            )
            publish(invalidated)
            emitted.append(invalidated)
    return tuple(emitted)
