"""Immutable canonical event envelope with explicit ordering and timestamp provenance."""

from __future__ import annotations

from dataclasses import dataclass

from momentum_research_lab.domain.enums import EventPhase, EventType, TimestampBasis
from momentum_research_lab.domain.identifiers import (
    EventId,
    InstrumentId,
    RunId,
    SourceId,
)
from momentum_research_lab.domain.primitives import TimestampNs


@dataclass(frozen=True, slots=True)
class EventTimestampBasis:
    exchange: TimestampBasis
    receive: TimestampBasis
    ingest: TimestampBasis
    availability: TimestampBasis
    barrier: TimestampBasis
    decision: TimestampBasis = TimestampBasis.UNAVAILABLE
    send: TimestampBasis = TimestampBasis.UNAVAILABLE
    acknowledgement: TimestampBasis = TimestampBasis.UNAVAILABLE

    def __post_init__(self) -> None:
        if any(
            not isinstance(value, TimestampBasis)
            for value in (
                self.exchange,
                self.receive,
                self.ingest,
                self.availability,
                self.barrier,
                self.decision,
                self.send,
                self.acknowledgement,
            )
        ):
            raise TypeError("all event timestamp bases must be TimestampBasis values")


@dataclass(frozen=True, slots=True)
class EventEnvelope:
    """Versioned event metadata with non-interchangeable time domains.

    The ordering key is K=(barrier_ts_ns, source_priority, source_sequence,
    ingest_sequence). Physical ingestion time is provenance, not logical event
    identity. Unknown receive/availability timestamps remain explicitly absent.
    """

    event_id: EventId
    event_type: EventType
    run_id: RunId
    phase: EventPhase
    source_id: SourceId
    producer_category: str
    source_rank: int
    source_priority: int
    ingest_sequence: int
    ingest_ts_ns: TimestampNs | None
    barrier_ts_ns: TimestampNs
    schema_version: int
    payload: object
    idempotency_key: str
    correlation_id: EventId
    ts_basis: EventTimestampBasis
    source_sequence: int = -1
    source_record_ordinal: int | None = None
    instrument_id: InstrumentId | None = None
    exchange_ts_ns: TimestampNs | None = None
    recv_ts_ns: TimestampNs | None = None
    available_at_ns: TimestampNs | None = None
    decision_ts_ns: TimestampNs | None = None
    send_ts_ns: TimestampNs | None = None
    ack_ts_ns: TimestampNs | None = None
    causation_id: EventId | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.event_id, EventId):
            raise TypeError("event_id must be an EventId")
        if not isinstance(self.event_type, EventType):
            raise TypeError("event_type must be an EventType")
        if not isinstance(self.run_id, RunId):
            raise TypeError("run_id must be a RunId")
        if not isinstance(self.phase, EventPhase):
            raise TypeError("phase must be an EventPhase")
        if not isinstance(self.source_id, SourceId):
            raise TypeError("source_id must be a SourceId")
        if not isinstance(self.producer_category, str) or not self.producer_category.strip():
            raise ValueError("producer_category must be nonempty")
        if self.instrument_id is not None and not isinstance(self.instrument_id, InstrumentId):
            raise TypeError("instrument_id must be an InstrumentId when supplied")
        if not isinstance(self.correlation_id, EventId):
            raise TypeError("correlation_id must be an EventId")
        if self.causation_id is not None and not isinstance(self.causation_id, EventId):
            raise TypeError("causation_id must be an EventId when supplied")
        if not isinstance(self.ts_basis, EventTimestampBasis):
            raise TypeError("ts_basis must be an EventTimestampBasis")
        if self.ingest_ts_ns is not None and not isinstance(self.ingest_ts_ns, TimestampNs):
            raise TypeError("ingest_ts_ns must be a TimestampNs when supplied")
        if not isinstance(self.barrier_ts_ns, TimestampNs):
            raise TypeError("barrier_ts_ns must be a TimestampNs")
        for name, timestamp in (
            ("exchange_ts_ns", self.exchange_ts_ns),
            ("recv_ts_ns", self.recv_ts_ns),
            ("available_at_ns", self.available_at_ns),
            ("decision_ts_ns", self.decision_ts_ns),
            ("send_ts_ns", self.send_ts_ns),
            ("ack_ts_ns", self.ack_ts_ns),
        ):
            if timestamp is not None and not isinstance(timestamp, TimestampNs):
                raise TypeError(f"{name} must be a TimestampNs when supplied")
        for name, value in (
            ("source_rank", self.source_rank),
            ("source_priority", self.source_priority),
            ("ingest_sequence", self.ingest_sequence),
            ("schema_version", self.schema_version),
        ):
            if isinstance(value, bool) or not isinstance(value, int):
                raise ValueError(f"{name} must be an integer")
        if not 0 <= self.source_rank <= 999:
            raise ValueError("source_rank must be between 0 and 999")
        if self.source_priority != self.phase.value * 1000 + self.source_rank:
            raise ValueError("source_priority must equal phase * 1000 + source_rank")
        if self.ingest_sequence < 0:
            raise ValueError("ingest_sequence must be nonnegative")
        if self.schema_version <= 0:
            raise ValueError("event schema version must be a positive integer")
        if isinstance(self.source_sequence, bool) or not isinstance(self.source_sequence, int):
            raise ValueError("source_sequence must be an integer")
        if self.source_sequence < -1:
            raise ValueError("source_sequence must be -1 or nonnegative")
        if self.source_record_ordinal is not None and (
            isinstance(self.source_record_ordinal, bool)
            or not isinstance(self.source_record_ordinal, int)
            or self.source_record_ordinal < 0
        ):
            raise ValueError("source_record_ordinal must be nonnegative when supplied")
        if not isinstance(self.idempotency_key, str) or not self.idempotency_key.strip():
            raise ValueError("idempotency_key must be a nonempty string")
        self._validate_timestamp_basis(
            "exchange_ts_ns",
            self.exchange_ts_ns,
            self.ts_basis.exchange,
            {TimestampBasis.SOURCE},
        )
        self._validate_timestamp_basis(
            "recv_ts_ns",
            self.recv_ts_ns,
            self.ts_basis.receive,
            {TimestampBasis.SYSTEM},
        )
        self._validate_timestamp_basis(
            "ingest_ts_ns",
            self.ingest_ts_ns,
            self.ts_basis.ingest,
            {TimestampBasis.SYSTEM},
        )
        self._validate_timestamp_basis(
            "available_at_ns",
            self.available_at_ns,
            self.ts_basis.availability,
            {TimestampBasis.SOURCE, TimestampBasis.SIMULATED},
        )
        self._validate_timestamp_basis(
            "barrier_ts_ns",
            self.barrier_ts_ns,
            self.ts_basis.barrier,
            {TimestampBasis.SIMULATED},
        )
        self._validate_timestamp_basis(
            "decision_ts_ns",
            self.decision_ts_ns,
            self.ts_basis.decision,
            {TimestampBasis.SIMULATED},
        )
        self._validate_timestamp_basis(
            "send_ts_ns",
            self.send_ts_ns,
            self.ts_basis.send,
            {TimestampBasis.SIMULATED},
        )
        self._validate_timestamp_basis(
            "ack_ts_ns",
            self.ack_ts_ns,
            self.ts_basis.acknowledgement,
            {TimestampBasis.SIMULATED},
        )
        if self.recv_ts_ns is not None and self.exchange_ts_ns is not None:
            if self.recv_ts_ns.value < self.exchange_ts_ns.value:
                raise ValueError("receive timestamp cannot precede exchange timestamp")
        upstream_ts = self.recv_ts_ns or self.exchange_ts_ns
        if (
            upstream_ts is not None
            and self.ingest_ts_ns is not None
            and self.ingest_ts_ns.value < upstream_ts.value
        ):
            raise ValueError("ingestion timestamp cannot precede available upstream timestamps")
        if (
            self.available_at_ns is not None
            and self.barrier_ts_ns.value < self.available_at_ns.value
        ):
            raise ValueError("event barrier cannot precede logical availability")
        if self.send_ts_ns is not None:
            if self.decision_ts_ns is None or self.send_ts_ns.value < self.decision_ts_ns.value:
                raise ValueError("send timestamp must follow a supplied decision timestamp")
        if self.ack_ts_ns is not None:
            if self.send_ts_ns is None or self.ack_ts_ns.value < self.send_ts_ns.value:
                raise ValueError("ack timestamp must follow a supplied send timestamp")

    @staticmethod
    def _validate_timestamp_basis(
        name: str,
        timestamp: TimestampNs | None,
        basis: TimestampBasis,
        allowed: set[TimestampBasis],
    ) -> None:
        if timestamp is None:
            if basis is not TimestampBasis.UNAVAILABLE:
                raise ValueError(f"{name} absent timestamp must use UNAVAILABLE basis")
        elif basis not in allowed:
            allowed_names = ", ".join(sorted(item.value for item in allowed))
            raise ValueError(f"{name} timestamp basis must be one of {allowed_names}")

    @property
    def ordering_key(self) -> tuple[int, int, int, int]:
        return (
            self.barrier_ts_ns.value,
            self.source_priority,
            self.source_sequence,
            self.ingest_sequence,
        )
