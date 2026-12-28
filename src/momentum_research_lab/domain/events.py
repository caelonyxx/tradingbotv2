"""Immutable canonical event envelope shared by all engine subsystems."""

from __future__ import annotations

from dataclasses import dataclass

from momentum_research_lab.domain.enums import EventType
from momentum_research_lab.domain.identifiers import EventId, SourceId
from momentum_research_lab.domain.primitives import TimestampNs

EVENT_ENVELOPE_SCHEMA_VERSION = 3


@dataclass(frozen=True, slots=True)
class EventEnvelope:
    """Versioned event metadata with distinct source, availability and barrier times.

    ingest_ts_ns records internal ingestion time. available_at_ns is the
    logical historical availability boundary and may precede physical ingestion.
    barrier_ts_ns is the scheduler ordering timestamp and cannot precede
    logical availability when that availability is known.
    """

    event_id: EventId
    event_type: EventType
    source_id: SourceId
    ingest_ts_ns: TimestampNs
    schema_version: int
    payload: object
    source_sequence: int | None = None
    exchange_ts_ns: TimestampNs | None = None
    recv_ts_ns: TimestampNs | None = None
    source_priority: int = 0
    source_record_ordinal: int | None = None
    ingest_sequence: int | None = None
    derived_event_ordinal: int | None = None
    available_at_ns: TimestampNs | None = None
    barrier_ts_ns: TimestampNs | None = None
    idempotency_key: str | None = None
    correlation_id: EventId | None = None
    causation_id: EventId | None = None
    producer_category: str | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.event_id, EventId):
            raise TypeError("event_id must be an EventId")
        if not isinstance(self.event_type, EventType):
            raise TypeError("event_type must be an EventType")
        if not isinstance(self.source_id, SourceId):
            raise TypeError("source_id must be a SourceId")
        if not isinstance(self.ingest_ts_ns, TimestampNs):
            raise TypeError("ingest_ts_ns must be a TimestampNs")
        if (
            isinstance(self.schema_version, bool)
            or not isinstance(self.schema_version, int)
            or self.schema_version <= 0
        ):
            raise ValueError("event schema version must be a positive integer")
        for name, timestamp in (
            ("exchange_ts_ns", self.exchange_ts_ns),
            ("recv_ts_ns", self.recv_ts_ns),
            ("available_at_ns", self.available_at_ns),
            ("barrier_ts_ns", self.barrier_ts_ns),
        ):
            if timestamp is not None and not isinstance(timestamp, TimestampNs):
                raise TypeError(f"{name} must be a TimestampNs when supplied")
        for name, identity in (
            ("correlation_id", self.correlation_id),
            ("causation_id", self.causation_id),
        ):
            if identity is not None and not isinstance(identity, EventId):
                raise TypeError(f"{name} must be an EventId when supplied")
        for name, value in (
            ("source_sequence", self.source_sequence),
            ("source_record_ordinal", self.source_record_ordinal),
            ("ingest_sequence", self.ingest_sequence),
            ("derived_event_ordinal", self.derived_event_ordinal),
        ):
            if value is not None and (
                isinstance(value, bool) or not isinstance(value, int) or value < 0
            ):
                raise ValueError(f"{name} must be a nonnegative integer when supplied")
        if isinstance(self.source_priority, bool) or not isinstance(self.source_priority, int):
            raise ValueError("source_priority must be an integer")
        if self.recv_ts_ns is not None and self.exchange_ts_ns is not None:
            if self.recv_ts_ns.value < self.exchange_ts_ns.value:
                raise ValueError("receive timestamp cannot precede exchange timestamp")
        upstream_ts = self.recv_ts_ns or self.exchange_ts_ns
        if upstream_ts is not None and self.ingest_ts_ns.value < upstream_ts.value:
            raise ValueError("ingestion timestamp cannot precede available upstream timestamps")
        if (
            self.available_at_ns is not None
            and self.barrier_ts_ns is not None
            and self.barrier_ts_ns.value < self.available_at_ns.value
        ):
            raise ValueError("event barrier cannot precede logical availability")
        if self.idempotency_key is not None and (
            not isinstance(self.idempotency_key, str) or not self.idempotency_key.strip()
        ):
            raise ValueError("idempotency_key must be a nonempty string when supplied")
        if self.idempotency_key is None:
            object.__setattr__(self, "idempotency_key", f"event:{self.event_id}")
        if self.correlation_id is None:
            object.__setattr__(self, "correlation_id", self.event_id)
        if self.producer_category is not None and (
            not isinstance(self.producer_category, str) or not self.producer_category.strip()
        ):
            raise ValueError("producer_category must be a nonempty string when supplied")
