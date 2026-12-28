"""Deterministic simulation timers with recurrence, cancellation and snapshots."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, replace

from momentum_research_lab.domain.enums import EventType
from momentum_research_lab.domain.events import EVENT_ENVELOPE_SCHEMA_VERSION, EventEnvelope
from momentum_research_lab.domain.identifiers import EventId, SourceId
from momentum_research_lab.domain.primitives import TimestampNs
from momentum_research_lab.engine.errors import TimerError
from momentum_research_lab.engine.events.payloads import TimerPayload
from momentum_research_lab.engine.scheduler.event_queue import EventQueue
from momentum_research_lab.infrastructure.hashing import sha256_canonical

_DEFAULT_TIMER_SOURCE_ID = SourceId("scheduler-timer")


@dataclass(frozen=True, slots=True)
class TimerState:
    timer_id: str
    event_id: EventId
    scheduled_at_ns: TimestampNs
    recurrence_interval_ns: int | None
    recurrence_count: int
    recurrence_index: int
    source_priority: int
    ingest_sequence: int
    correlation_id: EventId
    causation_id: EventId | None

    def __post_init__(self) -> None:
        if not self.timer_id.strip():
            raise ValueError("timer_id must be nonempty")
        if self.recurrence_interval_ns is not None and (
            isinstance(self.recurrence_interval_ns, bool)
            or not isinstance(self.recurrence_interval_ns, int)
            or self.recurrence_interval_ns < 1
        ):
            raise ValueError("recurrence_interval_ns must be positive")
        if (
            isinstance(self.recurrence_count, bool)
            or not isinstance(self.recurrence_count, int)
            or self.recurrence_count < 0
        ):
            raise ValueError("recurrence_count must be nonnegative")
        if self.recurrence_interval_ns is None and self.recurrence_count != 0:
            raise ValueError("one-shot timers cannot have a recurrence count")
        if (
            isinstance(self.recurrence_index, bool)
            or not isinstance(self.recurrence_index, int)
            or self.recurrence_index < 0
        ):
            raise ValueError("recurrence_index must be nonnegative")
        if isinstance(self.source_priority, bool) or not isinstance(self.source_priority, int):
            raise ValueError("timer source_priority must be an integer")
        if (
            isinstance(self.ingest_sequence, bool)
            or not isinstance(self.ingest_sequence, int)
            or self.ingest_sequence < 0
        ):
            raise ValueError("timer ingest_sequence must be nonnegative")


@dataclass(frozen=True, slots=True)
class TimerSnapshot:
    schema_version: int
    states: tuple[TimerState, ...]
    used_timer_ids: tuple[str, ...]

    def __post_init__(self) -> None:
        if self.schema_version != 1:
            raise ValueError("unsupported timer snapshot schema version")
        state_ids = [item.timer_id for item in self.states]
        if len(state_ids) != len(set(state_ids)):
            raise ValueError("timer snapshot contains duplicate active timer IDs")
        if len(self.used_timer_ids) != len(set(self.used_timer_ids)):
            raise ValueError("timer snapshot contains duplicate timer identities")
        if not set(state_ids).issubset(set(self.used_timer_ids)):
            raise ValueError("active timer identity is missing from used_timer_ids")


class TimerManager:
    """Timer callbacks are events in the same queue, never OS timer callbacks."""

    def __init__(
        self,
        queue: EventQueue,
        *,
        source_id: SourceId = _DEFAULT_TIMER_SOURCE_ID,
        snapshot: TimerSnapshot | None = None,
    ) -> None:
        self.queue = queue
        self.source_id = source_id
        self._states: dict[str, TimerState] = {}
        self._used_timer_ids: set[str] = set()
        if snapshot is not None:
            self._states = {item.timer_id: item for item in snapshot.states}
            self._used_timer_ids = set(snapshot.used_timer_ids)
            for state in self._states.values():
                if not self.queue.contains(state.event_id):
                    self.queue.put(self._event_from_state(state))

    def schedule(
        self,
        timer_id: str,
        scheduled_at_ns: TimestampNs,
        *,
        ingest_sequence: int,
        source_priority: int = 0,
        recurrence_interval_ns: int | None = None,
        recurrence_count: int = 0,
        correlation_id: EventId | None = None,
        before_commit: Callable[[EventEnvelope], None] | None = None,
    ) -> EventEnvelope:
        if not timer_id.strip():
            raise TimerError("timer_id must be nonempty")
        if timer_id in self._used_timer_ids:
            raise TimerError(
                "timer identity cannot be reused within one scheduler history",
                context={"timer_id": timer_id},
            )
        if recurrence_interval_ns is None and recurrence_count != 0:
            raise TimerError("recurrence_count requires a recurrence interval")
        if recurrence_interval_ns is not None and (
            isinstance(recurrence_interval_ns, bool)
            or not isinstance(recurrence_interval_ns, int)
            or recurrence_interval_ns < 1
        ):
            raise TimerError("recurrence_interval_ns must be positive")
        if (
            isinstance(recurrence_count, bool)
            or not isinstance(recurrence_count, int)
            or recurrence_count < 0
        ):
            raise TimerError("recurrence_count must be nonnegative")
        if (
            isinstance(ingest_sequence, bool)
            or not isinstance(ingest_sequence, int)
            or ingest_sequence < 0
        ):
            raise TimerError("ingest_sequence must be nonnegative")
        if isinstance(source_priority, bool) or not isinstance(source_priority, int):
            raise TimerError("source_priority must be an integer")

        event_id = self._event_id(timer_id, scheduled_at_ns, 0)
        root_correlation = correlation_id or event_id
        state = TimerState(
            timer_id=timer_id,
            event_id=event_id,
            scheduled_at_ns=scheduled_at_ns,
            recurrence_interval_ns=recurrence_interval_ns,
            recurrence_count=recurrence_count,
            recurrence_index=0,
            source_priority=source_priority,
            ingest_sequence=ingest_sequence,
            correlation_id=root_correlation,
            causation_id=None,
        )
        event = self._event_from_state(state)
        if before_commit is not None:
            before_commit(event)
        self.queue.put(event)
        self._states[timer_id] = state
        self._used_timer_ids.add(timer_id)
        return event

    def cancel(self, timer_id: str) -> bool:
        state = self._states.pop(timer_id, None)
        if state is None:
            return False
        self.queue.remove(state.event_id)
        return True

    def plan_next(self, event: EventEnvelope, *, next_ingest_sequence: int) -> EventEnvelope | None:
        """Prepare a recurrence without mutating timer or queue state."""
        state = self._state_for_firing(event)
        if state.recurrence_interval_ns is None or state.recurrence_index >= state.recurrence_count:
            return None
        next_index = state.recurrence_index + 1
        next_time = TimestampNs(state.scheduled_at_ns.value + state.recurrence_interval_ns)
        next_state = replace(
            state,
            event_id=self._event_id(state.timer_id, next_time, next_index),
            scheduled_at_ns=next_time,
            recurrence_index=next_index,
            ingest_sequence=next_ingest_sequence,
            causation_id=event.event_id,
        )
        return self._event_from_state(next_state)

    def commit_fired(self, event: EventEnvelope, next_event: EventEnvelope | None) -> None:
        """Commit timer lifecycle after its firing event has been applied."""
        state = self._state_for_firing(event)
        if next_event is None:
            self._states.pop(state.timer_id, None)
            return
        if (
            next_event.event_type is not EventType.TIMER_FIRED
            or not isinstance(next_event.payload, TimerPayload)
            or next_event.payload.timer_id != state.timer_id
            or next_event.payload.recurrence_index != state.recurrence_index + 1
            or next_event.causation_id != event.event_id
        ):
            raise TimerError("prepared recurring timer event does not match its parent firing")
        if not self.queue.contains(next_event.event_id):
            self.queue.put(next_event)
        self._states[state.timer_id] = TimerState(
            timer_id=state.timer_id,
            event_id=next_event.event_id,
            scheduled_at_ns=next_event.payload.scheduled_at_ns,
            recurrence_interval_ns=state.recurrence_interval_ns,
            recurrence_count=state.recurrence_count,
            recurrence_index=next_event.payload.recurrence_index,
            source_priority=next_event.source_priority,
            ingest_sequence=next_event.ingest_sequence or 0,
            correlation_id=next_event.correlation_id or state.correlation_id,
            causation_id=next_event.causation_id,
        )

    def on_fired(self, event: EventEnvelope, *, next_ingest_sequence: int) -> EventEnvelope | None:
        """Convenience lifecycle operation for callers outside the scheduler."""
        next_event = self.plan_next(event, next_ingest_sequence=next_ingest_sequence)
        self.commit_fired(event, next_event)
        return next_event

    def _state_for_firing(self, event: EventEnvelope) -> TimerState:
        if event.event_type is not EventType.TIMER_FIRED or not isinstance(
            event.payload, TimerPayload
        ):
            raise TimerError("event is not a registered timer firing")
        state = self._states.get(event.payload.timer_id)
        if state is None or state.event_id != event.event_id:
            raise TimerError(
                "timer firing does not match an active scheduled timer",
                context={"timer_id": event.payload.timer_id, "event_id": str(event.event_id)},
            )
        return state

    def snapshot(self) -> TimerSnapshot:
        return TimerSnapshot(
            1,
            tuple(sorted(self._states.values(), key=lambda item: item.timer_id)),
            tuple(sorted(self._used_timer_ids)),
        )

    @staticmethod
    def _event_id(timer_id: str, scheduled_at_ns: TimestampNs, recurrence_index: int) -> EventId:
        digest = sha256_canonical(
            {
                "kind": "simulation-timer",
                "timer_id": timer_id,
                "scheduled_at_ns": scheduled_at_ns.value,
                "recurrence_index": recurrence_index,
            }
        )
        return EventId(f"timer-{digest}")

    def _event_from_state(self, state: TimerState) -> EventEnvelope:
        return EventEnvelope(
            event_id=state.event_id,
            event_type=EventType.TIMER_FIRED,
            source_id=self.source_id,
            ingest_ts_ns=state.scheduled_at_ns,
            schema_version=EVENT_ENVELOPE_SCHEMA_VERSION,
            payload=TimerPayload(state.timer_id, state.scheduled_at_ns, state.recurrence_index),
            source_priority=state.source_priority,
            ingest_sequence=state.ingest_sequence,
            available_at_ns=state.scheduled_at_ns,
            barrier_ts_ns=state.scheduled_at_ns,
            idempotency_key=f"timer:{state.timer_id}:{state.recurrence_index}",
            correlation_id=state.correlation_id,
            causation_id=state.causation_id,
            producer_category="timer",
        )

    @classmethod
    def restore(
        cls,
        snapshot: TimerSnapshot,
        queue: EventQueue,
        *,
        source_id: SourceId = _DEFAULT_TIMER_SOURCE_ID,
    ) -> TimerManager:
        return cls(queue, source_id=source_id, snapshot=snapshot)
