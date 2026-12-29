"""Typed Stage 5 feature events and explicit event-registry extension."""

from dataclasses import dataclass

from momentum_research_lab.domain.enums import EventType
from momentum_research_lab.domain.events import EVENT_ENVELOPE_SCHEMA_VERSION
from momentum_research_lab.domain.identifiers import EventId, InstrumentId
from momentum_research_lab.domain.primitives import TimestampNs
from momentum_research_lab.engine.events.registry import EventDefinition, EventRegistry, build_default_event_registry
from momentum_research_lab.engine.events.payloads import EntityReferencePayload
from momentum_research_lab.features.identifiers import FeatureId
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
        if not self.feature_result_id or not self.feature_version:
            raise ValueError("feature result ID and version must be nonempty")
        if self.available_at_ns.value < self.observation_ts_ns.value:
            raise ValueError("feature availability cannot precede its observation")
        if len(self.lineage_digest) != 64:
            raise ValueError("lineage digest must be SHA-256")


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
    registry.register(EventDefinition(
        EventType.FEATURE_UPDATED, FeatureUpdatedPayload, EVENT_ENVELOPE_SCHEMA_VERSION,
        "feature-engine",
        ("feature_result_id", "feature_id", "feature_version", "instrument_id",
         "observation_ts_ns", "available_at_ns", "validity_status", "lineage_digest", "causation_id"),
    ))
    registry.register(EventDefinition(
        EventType.FEATURE_INVALIDATED, FeatureInvalidatedPayload, EVENT_ENVELOPE_SCHEMA_VERSION,
        "feature-engine",
        ("feature_id", "instrument_id", "affected_observation_ts_ns", "invalidation_reason",
         "source_event_id", "dependency_reference"),
    ))
    return registry
