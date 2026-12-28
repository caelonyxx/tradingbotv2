"""Explicit conversion from validated Stage 3 records to canonical events."""

from __future__ import annotations

from momentum_research_lab.domain.enums import EventType
from momentum_research_lab.domain.events import EVENT_ENVELOPE_SCHEMA_VERSION, EventEnvelope
from momentum_research_lab.domain.identifiers import (
    DatasetId,
    DatasetRevisionId,
    EventId,
)
from momentum_research_lab.domain.market_data import DailyBar
from momentum_research_lab.domain.primitives import TimestampNs
from momentum_research_lab.engine.events.identifiers import (
    event_idempotency_key,
    market_data_event_id,
)
from momentum_research_lab.engine.events.payloads import MarketDataReferencePayload


def bar_close_event(
    bar: DailyBar,
    *,
    dataset_id: DatasetId,
    dataset_revision_id: DatasetRevisionId,
    source_record_id: str,
    ingest_ts_ns: TimestampNs,
    ingest_sequence: int,
    source_priority: int = 0,
    source_sequence: int | None = None,
    source_record_ordinal: int | None = None,
    recv_ts_ns: TimestampNs | None = None,
    correlation_id: EventId | None = None,
) -> EventEnvelope:
    """Create a BAR_CLOSE event whose barrier respects Stage 3 logical availability.

    The caller must supply the actual internal ingestion timestamp and an
    immutable dataset revision. DailyBar.as_of_ingest_ns is used as logical
    availability; physical ingestion is never substituted for that cutoff.
    """
    event_id = market_data_event_id(
        source_id=bar.source_id,
        instrument_id=bar.instrument_id,
        interval=bar.interval.value,
        source_record_id=source_record_id,
        source_revision_id=bar.revision_id,
    )
    available_at_ns = bar.as_of_ingest_ns
    payload = MarketDataReferencePayload(
        dataset_id=dataset_id,
        dataset_revision_id=dataset_revision_id,
        instrument_id=bar.instrument_id,
        source_id=bar.source_id,
        source_record_id=source_record_id,
        source_revision_id=bar.revision_id,
        event_kind=EventType.BAR_CLOSE.value,
        valid_from_ns=bar.bar_start_ns,
        valid_to_ns=bar.bar_end_ns,
    )
    return EventEnvelope(
        event_id=event_id,
        event_type=EventType.BAR_CLOSE,
        source_id=bar.source_id,
        ingest_ts_ns=ingest_ts_ns,
        schema_version=EVENT_ENVELOPE_SCHEMA_VERSION,
        payload=payload,
        source_sequence=source_sequence,
        exchange_ts_ns=bar.bar_end_ns,
        recv_ts_ns=recv_ts_ns,
        source_priority=source_priority,
        source_record_ordinal=source_record_ordinal,
        ingest_sequence=ingest_sequence,
        available_at_ns=available_at_ns,
        barrier_ts_ns=available_at_ns,
        idempotency_key=event_idempotency_key(event_id),
        correlation_id=correlation_id,
        producer_category="market-data",
    )
