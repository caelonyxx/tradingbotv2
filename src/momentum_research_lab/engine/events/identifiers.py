"""Stable cryptographic event and idempotency identities."""

from __future__ import annotations

from momentum_research_lab.domain.enums import EventType
from momentum_research_lab.domain.identifiers import EventId, InstrumentId, SourceId
from momentum_research_lab.infrastructure.hashing import sha256_canonical


def market_data_event_id(
    *,
    source_id: SourceId,
    instrument_id: InstrumentId,
    interval: str,
    source_record_id: str,
    source_revision_id: str,
) -> EventId:
    """Create a stable identity that keeps corrected source revisions distinct."""
    if not interval.strip() or not source_record_id.strip() or not source_revision_id.strip():
        raise ValueError("market-data event identity inputs must be nonempty")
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
    return EventId(f"evt-{digest}")


def derived_event_id(
    *,
    parent_event_id: EventId,
    handler_id: str,
    derived_ordinal: int,
    event_type: EventType,
) -> EventId:
    """Create a deterministic child identity from its parent and handler output order."""
    if not handler_id.strip():
        raise ValueError("handler_id must be nonempty")
    if isinstance(derived_ordinal, bool) or derived_ordinal < 0:
        raise ValueError("derived_ordinal must be nonnegative")
    digest = sha256_canonical(
        {
            "kind": "derived-event",
            "parent_event_id": str(parent_event_id),
            "handler_id": handler_id,
            "derived_ordinal": derived_ordinal,
            "event_type": event_type.value,
        }
    )
    return EventId(f"evt-{digest}")


def event_idempotency_key(event_id: EventId) -> str:
    return f"event:{event_id}"
