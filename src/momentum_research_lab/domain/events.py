"""Immutable event envelope; intentionally no dispatcher or event queue."""

from dataclasses import dataclass
from typing import Any

from momentum_research_lab.domain.enums import EventType
from momentum_research_lab.domain.identifiers import EventId, SourceId
from momentum_research_lab.domain.primitives import TimestampNs


@dataclass(frozen=True, slots=True)
class EventEnvelope:
    event_id: EventId
    event_type: EventType
    source_id: SourceId
    ingest_ts_ns: TimestampNs
    schema_version: int
    payload: Any
    source_sequence: int | None = None
    exchange_ts_ns: TimestampNs | None = None
    recv_ts_ns: TimestampNs | None = None

    def __post_init__(self) -> None:
        if self.schema_version <= 0:
            raise ValueError("event schema version must be positive")
        if self.source_sequence is not None and self.source_sequence < 0:
            raise ValueError("source sequence must be nonnegative")
        if self.recv_ts_ns is not None and self.exchange_ts_ns is not None:
            if self.recv_ts_ns.value < self.exchange_ts_ns.value:
                raise ValueError("receive timestamp cannot precede exchange timestamp")
        upstream_ts = self.recv_ts_ns or self.exchange_ts_ns or self.ingest_ts_ns
        if self.ingest_ts_ns.value < upstream_ts.value:
            raise ValueError("ingestion timestamp cannot precede available upstream timestamps")
