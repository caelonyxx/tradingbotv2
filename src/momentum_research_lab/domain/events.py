"""Immutable canonical event envelope shared by all engine subsystems."""

from __future__ import annotations

from dataclasses import dataclass

from momentum_research_lab.domain.enums import EventType
from momentum_research_lab.domain.identifiers import EventId, SourceId
from momentum_research_lab.domain.primitives import TimestampNs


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
    available_at_ns: TimestampNs | None = None
    barrier_ts_ns: TimestampNs | None = None
    idempotency_key: str | None = None
    correlation_id: EventId | None = None
    causation_id: EventId | None = None

    def __post_init__(self) -> None:
        if isinstance(self.schema_version, bool) or self.schema_version <= 0:
            raise ValueError("event schema version must be a positive integer")
        for name, value in (
            ("source_sequence", self.source_sequence),
            ("source_record_ordinal", self.source_record_ordinal),
            ("ingest_sequence", self.ingest_sequence),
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
        if self.idempotency_key is not None and not self.idempotency_key.strip():
            raise ValueError("idempotency_key must be nonempty when supplied")
