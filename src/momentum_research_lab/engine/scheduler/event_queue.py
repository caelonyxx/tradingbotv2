"""Deterministic heap-backed event queue with identity and ordering conflict checks."""

from __future__ import annotations

import heapq
from collections.abc import Iterable
from dataclasses import dataclass, field
from enum import StrEnum

from momentum_research_lab.domain.events import EventEnvelope
from momentum_research_lab.domain.identifiers import EventId
from momentum_research_lab.domain.primitives import TimestampNs
from momentum_research_lab.engine.errors import (
    IdempotencyConflictError,
    OrderingConflictError,
    QueueCapacityExceededError,
)
from momentum_research_lab.engine.events.identifiers import event_content_digest
from momentum_research_lab.engine.events.registry import EventRegistry
from momentum_research_lab.engine.scheduler.ordering import EventOrderingKey


class QueueInsertStatus(StrEnum):
    INSERTED = "INSERTED"
    DUPLICATE = "DUPLICATE"


@dataclass(frozen=True, slots=True)
class EventQueueSnapshot:
    schema_version: int
    events: tuple[EventEnvelope, ...]

    def __post_init__(self) -> None:
        if (
            isinstance(self.schema_version, bool)
            or not isinstance(self.schema_version, int)
            or self.schema_version != 1
        ):
            raise ValueError("unsupported event queue snapshot schema version")
        event_ids = [str(item.event_id) for item in self.events]
        if len(event_ids) != len(set(event_ids)):
            raise ValueError("event queue snapshot contains duplicate event IDs")


@dataclass(order=True, frozen=True, slots=True)
class _QueueEntry:
    key: EventOrderingKey
    event: EventEnvelope = field(compare=False)


class EventQueue:
    """O(log n) insert/pop, O(1) peek, O(n log n) snapshot and O(n) removal."""

    def __init__(
        self,
        registry: EventRegistry,
        *,
        max_pending: int | None = None,
        snapshot: EventQueueSnapshot | None = None,
    ) -> None:
        if max_pending is not None and (
            isinstance(max_pending, bool)
            or not isinstance(max_pending, int)
            or max_pending < 1
        ):
            raise ValueError("max_pending must be a positive integer when supplied")
        self.registry = registry
        self.max_pending = max_pending
        self._heap: list[_QueueEntry] = []
        self._events: dict[str, EventEnvelope] = {}
        self._digests: dict[str, str] = {}
        self._keys: dict[EventOrderingKey, str] = {}
        if snapshot is not None:
            if max_pending is not None and len(snapshot.events) > max_pending:
                raise QueueCapacityExceededError(
                    "queue snapshot exceeds configured pending-event capacity",
                    context={"snapshot_size": len(snapshot.events), "max_pending": max_pending},
                )
            self.put_batch(snapshot.events)

    def _validate_event(self, event: EventEnvelope) -> tuple[EventOrderingKey, str]:
        self.registry.validate(event)
        key = EventOrderingKey.from_event(event)
        return key, event_content_digest(event)

    def validate_batch(self, events: Iterable[EventEnvelope]) -> None:
        """Preflight a batch so the scheduler can validate derived events before commit."""
        batch = tuple(events)
        batch_ids: dict[str, str] = {}
        batch_keys: dict[EventOrderingKey, str] = {}
        additions = 0
        for event in batch:
            key, digest = self._validate_event(event)
            event_key = str(event.event_id)
            previous_digest = batch_ids.get(event_key)
            if previous_digest is not None:
                if previous_digest != digest:
                    raise IdempotencyConflictError(
                        "event ID occurs more than once with different content in queue batch",
                        context={"event_id": event_key},
                    )
                continue
            batch_ids[event_key] = digest
            current_digest = self._digests.get(event_key)
            if current_digest is not None:
                if current_digest != digest:
                    raise IdempotencyConflictError(
                        "queued event ID was reused with different content",
                        context={"event_id": event_key},
                    )
                continue
            existing_key_id = self._keys.get(key)
            if existing_key_id is not None and existing_key_id != event_key:
                raise OrderingConflictError(
                    "distinct events have an identical complete ordering key",
                    context={"event_id": event_key, "conflicting_event_id": existing_key_id},
                )
            batch_key_id = batch_keys.get(key)
            if batch_key_id is not None and batch_key_id != event_key:
                raise OrderingConflictError(
                    "queue batch contains distinct events with an identical ordering key",
                    context={"event_id": event_key, "conflicting_event_id": batch_key_id},
                )
            batch_keys[key] = event_key
            additions += 1
        if self.max_pending is not None and len(self) + additions > self.max_pending:
            raise QueueCapacityExceededError(
                "event queue capacity would be exceeded",
                context={
                    "pending": len(self),
                    "additions": additions,
                    "max_pending": self.max_pending,
                },
            )

    def put(self, event: EventEnvelope) -> QueueInsertStatus:
        self.validate_batch((event,))
        return self._insert_validated(event)

    def put_batch(self, events: Iterable[EventEnvelope]) -> tuple[QueueInsertStatus, ...]:
        batch = tuple(events)
        self.validate_batch(batch)
        return tuple(self._insert_validated(event) for event in batch)

    def _insert_validated(self, event: EventEnvelope) -> QueueInsertStatus:
        event_key = str(event.event_id)
        digest = event_content_digest(event)
        current_digest = self._digests.get(event_key)
        if current_digest is not None:
            if current_digest != digest:
                raise IdempotencyConflictError(
                    "queued event ID was reused with different content",
                    context={"event_id": event_key},
                )
            return QueueInsertStatus.DUPLICATE
        key = EventOrderingKey.from_event(event)
        conflict = self._keys.get(key)
        if conflict is not None and conflict != event_key:
            raise OrderingConflictError(
                "distinct events have an identical complete ordering key",
                context={"event_id": event_key, "conflicting_event_id": conflict},
            )
        heapq.heappush(self._heap, _QueueEntry(key, event))
        self._events[event_key] = event
        self._digests[event_key] = digest
        self._keys[key] = event_key
        return QueueInsertStatus.INSERTED

    def peek(self) -> EventEnvelope | None:
        return self._heap[0].event if self._heap else None

    def pop(self) -> EventEnvelope | None:
        if not self._heap:
            return None
        entry = heapq.heappop(self._heap)
        self._discard(entry)
        return entry.event

    def pop_eligible(self, boundary: TimestampNs) -> EventEnvelope | None:
        next_event = self.peek()
        if (
            next_event is None
            or next_event.barrier_ts_ns is None
            or next_event.barrier_ts_ns.value > boundary.value
        ):
            return None
        return self.pop()

    def remove(self, event_id: EventId) -> bool:
        event_key = str(event_id)
        event = self._events.get(event_key)
        if event is None:
            return False
        key = EventOrderingKey.from_event(event)
        self._heap = [entry for entry in self._heap if entry.event.event_id != event_id]
        heapq.heapify(self._heap)
        self._events.pop(event_key, None)
        self._digests.pop(event_key, None)
        self._keys.pop(key, None)
        return True

    def contains(self, event_id: EventId) -> bool:
        return str(event_id) in self._events

    @property
    def pending_events(self) -> tuple[EventEnvelope, ...]:
        return tuple(entry.event for entry in sorted(self._heap))

    def snapshot(self) -> EventQueueSnapshot:
        return EventQueueSnapshot(1, self.pending_events)

    def __len__(self) -> int:
        return len(self._heap)

    def _discard(self, entry: _QueueEntry) -> None:
        event_key = str(entry.event.event_id)
        self._events.pop(event_key, None)
        self._digests.pop(event_key, None)
        self._keys.pop(entry.key, None)

    @classmethod
    def restore(
        cls,
        snapshot: EventQueueSnapshot,
        registry: EventRegistry,
        *,
        max_pending: int | None = None,
    ) -> EventQueue:
        return cls(registry, max_pending=max_pending, snapshot=snapshot)
