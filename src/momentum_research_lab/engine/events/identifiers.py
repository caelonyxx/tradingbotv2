"""Stable cryptographic event, correlation and idempotency identities."""

from __future__ import annotations

from momentum_research_lab.domain.enums import EventType
from momentum_research_lab.domain.events import EventEnvelope
from momentum_research_lab.domain.identifiers import EventId, InstrumentId, RunId, SourceId
from momentum_research_lab.domain.primitives import TimestampNs
from momentum_research_lab.infrastructure.hashing import sha256_canonical


def canonical_event_id(
    *,
    run_id: RunId,
    barrier_ts_ns: TimestampNs,
    source_priority: int,
    source_sequence: int,
    ingest_sequence: int,
    event_type: EventType,
    instrument_id: InstrumentId | None,
) -> EventId:
    """Hash the Stage 1 canonical identity tuple (run_id, K, event_type, instrument_id)."""
    if source_sequence < -1 or ingest_sequence < 0:
        raise ValueError("event ordering sequences are invalid")
    ordering_key = (
        barrier_ts_ns.value,
        source_priority,
        source_sequence,
        ingest_sequence,
    )
    digest = sha256_canonical(
        {
            "run_id": str(run_id),
            "ordering_key": ordering_key,
            "event_type": event_type.value,
            "instrument_id": str(instrument_id) if instrument_id is not None else None,
        }
    )
    return EventId(f"evt-{digest}")


def market_data_event_id(
    *,
    run_id: RunId,
    barrier_ts_ns: TimestampNs,
    source_priority: int,
    source_sequence: int,
    ingest_sequence: int,
    event_type: EventType,
    instrument_id: InstrumentId,
) -> EventId:
    """Canonical event identity; source revision affects deterministic ingest sequencing."""
    return canonical_event_id(
        run_id=run_id,
        barrier_ts_ns=barrier_ts_ns,
        source_priority=source_priority,
        source_sequence=source_sequence,
        ingest_sequence=ingest_sequence,
        event_type=event_type,
        instrument_id=instrument_id,
    )


def market_data_idempotency_key(
    *,
    source_id: SourceId,
    instrument_id: InstrumentId,
    interval: str,
    source_record_id: str,
    source_revision_id: str,
) -> str:
    """Identify a source record revision independently from its run-specific event ID."""
    if not interval.strip() or not source_record_id.strip() or not source_revision_id.strip():
        raise ValueError("market-data idempotency inputs must be nonempty")
    digest = sha256_canonical(
        {
            "kind": "market-data",
            "source_id": str(source_id),
            "instrument_id": str(instrument_id),
            "interval": interval,
            "source_record_id": source_record_id,
            "source_revision_id": source_revision_id,
        }
    )
    return f"market-data:{digest}"


def decision_cycle_id(run_id: RunId, barrier_ts_ns: TimestampNs) -> EventId:
    digest = sha256_canonical(
        {"kind": "decision-cycle", "run_id": str(run_id), "barrier_ts_ns": barrier_ts_ns.value}
    )
    return EventId(f"cycle-{digest}")


def derived_event_id(
    *,
    run_id: RunId,
    barrier_ts_ns: TimestampNs,
    source_priority: int,
    source_sequence: int,
    ingest_sequence: int,
    event_type: EventType,
    instrument_id: InstrumentId | None,
) -> EventId:
    """Derived events use the same run/order identity contract as source events."""
    return canonical_event_id(
        run_id=run_id,
        barrier_ts_ns=barrier_ts_ns,
        source_priority=source_priority,
        source_sequence=source_sequence,
        ingest_sequence=ingest_sequence,
        event_type=event_type,
        instrument_id=instrument_id,
    )


def event_idempotency_key(event_id: EventId) -> str:
    return f"event:{event_id}"


def event_content_digest(event: EventEnvelope) -> str:
    """Hash semantic envelope content; physical wall-clock ingestion is excluded."""
    return sha256_canonical(
        {
            "run_id": str(event.run_id),
            "event_type": event.event_type.value,
            "schema_version": event.schema_version,
            "phase": event.phase.value,
            "source_id": str(event.source_id),
            "source_rank": event.source_rank,
            "source_priority": event.source_priority,
            "source_sequence": event.source_sequence,
            "source_record_ordinal": event.source_record_ordinal,
            "ingest_sequence": event.ingest_sequence,
            "exchange_ts_ns": event.exchange_ts_ns,
            "recv_ts_ns": event.recv_ts_ns,
            "available_at_ns": event.available_at_ns,
            "barrier_ts_ns": event.barrier_ts_ns,
            "decision_ts_ns": event.decision_ts_ns,
            "send_ts_ns": event.send_ts_ns,
            "ack_ts_ns": event.ack_ts_ns,
            "ts_basis": event.ts_basis,
            "instrument_id": event.instrument_id,
            "payload": event.payload,
            "correlation_id": event.correlation_id,
            "causation_id": event.causation_id,
        }
    )
