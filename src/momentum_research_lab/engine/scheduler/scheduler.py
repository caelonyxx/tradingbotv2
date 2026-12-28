"""Single-owner event scheduling, transactional dispatch and barrier processing."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, replace

from momentum_research_lab.domain.enums import EventType
from momentum_research_lab.domain.events import EventEnvelope
from momentum_research_lab.domain.identifiers import EventId
from momentum_research_lab.domain.primitives import TimestampNs
from momentum_research_lab.engine.errors import (
    EventCascadeLimitError,
    LateEventError,
    SchedulerProcessingError,
)
from momentum_research_lab.engine.events.dispatcher import EventBus
from momentum_research_lab.engine.events.results import DispatchResult, DispatchStatus
from momentum_research_lab.engine.events.payloads import TimerPayload
from momentum_research_lab.engine.scheduler.anomalies import (
    ClockSkewMonitor,
    SchedulerAnomaly,
    SequenceMonitor,
    SequenceMonitorSnapshot,
)
from momentum_research_lab.engine.scheduler.barrier import (
    BarrierCoordinator,
    BarrierCoordinatorSnapshot,
    BarrierStatus,
)
from momentum_research_lab.engine.scheduler.clock import SimulationClock, SimulationClockSnapshot
from momentum_research_lab.engine.scheduler.event_queue import EventQueue, EventQueueSnapshot
from momentum_research_lab.engine.scheduler.timers import TimerManager, TimerSnapshot
from momentum_research_lab.engine.scheduler.watermark import WatermarkSnapshot, WatermarkTracker


@dataclass(frozen=True, slots=True)
class SchedulerStep:
    event: EventEnvelope
    dispatch: DispatchResult
    derived_events_enqueued: int
    anomalies: tuple[SchedulerAnomaly, ...]


@dataclass(frozen=True, slots=True)
class SchedulerSnapshot:
    schema_version: int
    queue: EventQueueSnapshot
    clock: SimulationClockSnapshot
    timers: TimerSnapshot
    barriers: BarrierCoordinatorSnapshot
    watermarks: WatermarkSnapshot
    sequences: SequenceMonitorSnapshot
    next_ingest_sequence: int
    cascade_depths: tuple[tuple[EventId, int], ...]

    def __post_init__(self) -> None:
        if self.schema_version != 1:
            raise ValueError("unsupported scheduler snapshot schema version")
        if (
            isinstance(self.next_ingest_sequence, bool)
            or not isinstance(self.next_ingest_sequence, int)
            or self.next_ingest_sequence < 0
        ):
            raise ValueError("next_ingest_sequence must be nonnegative")
        ids = [item[0] for item in self.cascade_depths]
        if len(ids) != len(set(ids)) or any(depth < 0 for _, depth in self.cascade_depths):
            raise ValueError("invalid cascade-depth snapshot")


class EventScheduler:
    """Serial coordinator; callbacks commit state proposals before idempotency acknowledgement."""

    def __init__(
        self,
        event_bus: EventBus,
        queue: EventQueue,
        clock: SimulationClock | None = None,
        timers: TimerManager | None = None,
        barriers: BarrierCoordinator | None = None,
        watermarks: WatermarkTracker | None = None,
        sequence_monitor: SequenceMonitor | None = None,
        clock_skew_monitor: ClockSkewMonitor | None = None,
        *,
        max_derived_events_per_dispatch: int = 1_000,
        max_cascade_depth: int = 100,
        next_ingest_sequence: int = 0,
        snapshot: SchedulerSnapshot | None = None,
    ) -> None:
        if max_derived_events_per_dispatch < 1 or max_cascade_depth < 1:
            raise ValueError("derived-event limits must be positive")
        self.event_bus = event_bus
        self.queue = queue
        self.clock = clock or SimulationClock()
        self.timers = timers or TimerManager(queue)
        self.barriers = barriers or BarrierCoordinator()
        self.watermarks = watermarks or WatermarkTracker()
        self.sequence_monitor = sequence_monitor or SequenceMonitor()
        self.clock_skew_monitor = clock_skew_monitor or ClockSkewMonitor()
        self.max_derived_events_per_dispatch = max_derived_events_per_dispatch
        self.max_cascade_depth = max_cascade_depth
        self._next_ingest_sequence = next_ingest_sequence
        self._cascade_depths: dict[EventId, int] = {}
        if snapshot is not None:
            self.clock = SimulationClock.restore(snapshot.clock)
            self.timers = TimerManager.restore(snapshot.timers, queue)
            self.barriers = BarrierCoordinator.restore(snapshot.barriers)
            self.watermarks = WatermarkTracker.restore(snapshot.watermarks)
            self.sequence_monitor = SequenceMonitor.restore(snapshot.sequences)
            self._next_ingest_sequence = snapshot.next_ingest_sequence
            self._cascade_depths = dict(snapshot.cascade_depths)

    def schedule(self, event: EventEnvelope) -> bool:
        if event.barrier_ts_ns is None:
            raise SchedulerProcessingError(
                "scheduled event requires a barrier timestamp",
                context={"event_id": str(event.event_id)},
            )
        if event.ingest_sequence is None:
            raise SchedulerProcessingError(
                "scheduled event requires an internal ingestion sequence",
                context={"event_id": str(event.event_id)},
            )
        current = self.clock.current_time_ns
        if current is not None and event.barrier_ts_ns.value < current.value:
            raise LateEventError(
                "late event cannot be inserted into committed simulation history",
                context={
                    "event_id": str(event.event_id),
                    "barrier_ts_ns": event.barrier_ts_ns.value,
                    "simulation_time_ns": current.value,
                },
            )
        inserted = self.queue.put(event).value == "INSERTED"
        self._next_ingest_sequence = max(
            self._next_ingest_sequence, event.ingest_sequence + 1
        )
        return inserted

    def process_next(
        self,
        commit: Callable[[DispatchResult], None],
        *,
        through: TimestampNs | None = None,
    ) -> SchedulerStep | None:
        """Process one event; a failed coordinator transaction leaves it queued for retry."""
        event = self.queue.pop() if through is None else self.queue.pop_eligible(through)
        if event is None:
            return None
        try:
            current = self.clock.current_time_ns
            if event.barrier_ts_ns is None:
                raise SchedulerProcessingError(
                    "queued event has no barrier timestamp",
                    context={"event_id": str(event.event_id)},
                )
            if current is not None and event.barrier_ts_ns.value < current.value:
                raise LateEventError(
                    "queued event is earlier than the committed simulation position",
                    context={"event_id": str(event.event_id)},
                )
            dispatch = self.event_bus.dispatch(event)
            if dispatch.status is DispatchStatus.DUPLICATE:
                self.clock.advance_event(event)
                return SchedulerStep(event, dispatch, 0, self._observe_anomalies(event))

            children: list[EventEnvelope] = []
            ordinal = 0
            next_ingest_sequence = self._next_ingest_sequence
            parent_depth = self._cascade_depths.get(event.event_id, 0)
            for handler_result in dispatch.handler_results:
                for child in handler_result.derived_events:
                    ordinal += 1
                    depth = parent_depth + 1
                    if ordinal > self.max_derived_events_per_dispatch:
                        raise EventCascadeLimitError(
                            "derived-event count exceeds the configured per-dispatch limit",
                            context={"event_id": str(event.event_id)},
                        )
                    if depth > self.max_cascade_depth:
                        raise EventCascadeLimitError(
                            "derived-event cascade depth exceeds the configured limit",
                            context={"event_id": str(event.event_id), "depth": depth},
                        )
                    child = replace(
                        child,
                        ingest_sequence=next_ingest_sequence,
                        derived_event_ordinal=ordinal,
                    )
                    next_ingest_sequence += 1
                    children.append(child)
            timer_next_event: EventEnvelope | None = None
            if event.event_type is EventType.TIMER_FIRED and isinstance(event.payload, TimerPayload):
                timer_next_event = self.timers.plan_next(
                    event, next_ingest_sequence=next_ingest_sequence
                )
                if timer_next_event is not None:
                    children.append(timer_next_event)
                    next_ingest_sequence += 1
            self.queue.validate_batch(children)
            try:
                commit(dispatch)
            except Exception:
                self.event_bus.abort(dispatch)
                raise
            self.event_bus.commit(dispatch)
            self.queue.put_batch(children)
            if event.event_type is EventType.TIMER_FIRED:
                self.timers.commit_fired(event, timer_next_event)
            self._next_ingest_sequence = next_ingest_sequence
            for child in children:
                if child.causation_id == event.event_id:
                    self._cascade_depths[child.event_id] = parent_depth + 1
            self._cascade_depths.pop(event.event_id, None)
            self.clock.advance_event(event)
            return SchedulerStep(
                event,
                dispatch,
                len(children),
                self._observe_anomalies(event),
            )
        except Exception:
            if "dispatch" in locals() and dispatch.status is DispatchStatus.PREPARED:
                try:
                    self.event_bus.abort(dispatch)
                except Exception:
                    pass
            try:
                self.queue.put(event)
            except Exception as queue_error:
                raise SchedulerProcessingError(
                    "failed event could not be returned to the pending queue",
                    context={"event_id": str(event.event_id)},
                ) from queue_error
            raise

    def process_barrier(
        self,
        barrier_id: str,
        boundary: TimestampNs,
        commit: Callable[[DispatchResult], None],
    ) -> tuple[SchedulerStep, ...]:
        """Process every eligible event; complete only after source/dataset completeness."""
        barrier = self.barriers.create(barrier_id, boundary)
        steps: list[SchedulerStep] = []
        try:
            while True:
                step = self.process_next(commit, through=boundary)
                if step is None:
                    break
                self.barriers.record_processed(barrier_id, step.event)
                steps.append(step)
            completed = self.barriers.try_complete(barrier_id, self.queue, self.watermarks)
            if completed.status is not BarrierStatus.COMPLETED:
                return tuple(steps)
            return tuple(steps)
        except Exception as exc:
            self.barriers.fail(barrier_id, str(exc) or type(exc).__name__)
            raise

    def _observe_anomalies(self, event: EventEnvelope) -> tuple[SchedulerAnomaly, ...]:
        anomalies: list[SchedulerAnomaly] = []
        sequence = self.sequence_monitor.observe(event)
        if sequence is not None:
            anomalies.append(sequence)
        skew = self.clock_skew_monitor.observe(event)
        if skew is not None:
            anomalies.append(skew)
        return tuple(anomalies)

    def snapshot(self) -> SchedulerSnapshot:
        return SchedulerSnapshot(
            1,
            self.queue.snapshot(),
            self.clock.snapshot(),
            self.timers.snapshot(),
            self.barriers.snapshot(),
            self.watermarks.snapshot(),
            self.sequence_monitor.snapshot(),
            self._next_ingest_sequence,
            tuple(sorted(self._cascade_depths.items(), key=lambda item: str(item[0]))),
        )

    @classmethod
    def restore(
        cls,
        snapshot: SchedulerSnapshot,
        event_bus: EventBus,
        queue: EventQueue,
        *,
        max_derived_events_per_dispatch: int = 1_000,
        max_cascade_depth: int = 100,
    ) -> EventScheduler:
        if not isinstance(snapshot, SchedulerSnapshot):
            raise TypeError("snapshot must be a SchedulerSnapshot")
        restored_queue = EventQueue.restore(
            snapshot.queue, queue.registry, max_pending=queue.max_pending
        )
        return cls(
            event_bus,
            restored_queue,
            max_derived_events_per_dispatch=max_derived_events_per_dispatch,
            max_cascade_depth=max_cascade_depth,
            snapshot=snapshot,
        )
