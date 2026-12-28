"""Canonical, insertion-independent event ordering keys."""

from __future__ import annotations

from dataclasses import dataclass

from momentum_research_lab.domain.events import EventEnvelope
from momentum_research_lab.engine.errors import InvalidSchedulerEventError


@dataclass(frozen=True, slots=True, order=True)
class EventOrderingKey:
    """Order by the Stage 1 primary tuple, then explicit stable tie-breakers.

    A supplied source sequence sorts before an absent one. Absence remains
    explicit on the envelope; the presence flag is comparator metadata only.
    Source-record ordinals and derived ordinals are likewise not source sequence
    numbers. Internal ingestion sequence is mandatory for queue insertion.
    """

    barrier_ts_ns: int
    source_priority: int
    source_sequence_missing: int
    source_sequence_value: int
    source_id: str
    source_record_ordinal_missing: int
    source_record_ordinal_value: int
    ingest_sequence: int
    derived_event_ordinal: int

    @classmethod
    def from_event(cls, event: EventEnvelope) -> EventOrderingKey:
        if event.barrier_ts_ns is None:
            raise InvalidSchedulerEventError(
                "scheduled event requires a barrier timestamp",
                context={"event_id": str(event.event_id)},
            )
        if event.ingest_sequence is None:
            raise InvalidSchedulerEventError(
                "scheduled event requires an internal ingestion sequence",
                context={"event_id": str(event.event_id)},
            )
        return cls(
            barrier_ts_ns=event.barrier_ts_ns.value,
            source_priority=event.source_priority,
            source_sequence_missing=0 if event.source_sequence is not None else 1,
            source_sequence_value=event.source_sequence or 0,
            source_id=str(event.source_id),
            source_record_ordinal_missing=(
                0 if event.source_record_ordinal is not None else 1
            ),
            source_record_ordinal_value=event.source_record_ordinal or 0,
            ingest_sequence=event.ingest_sequence,
            derived_event_ordinal=(
                -1 if event.derived_event_ordinal is None else event.derived_event_ordinal
            ),
        )

    def as_tuple(self) -> tuple[int, int, int, int, str, int, int, int, int]:
        return (
            self.barrier_ts_ns,
            self.source_priority,
            self.source_sequence_missing,
            self.source_sequence_value,
            self.source_id,
            self.source_record_ordinal_missing,
            self.source_record_ordinal_value,
            self.ingest_sequence,
            self.derived_event_ordinal,
        )
