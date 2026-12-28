"""Single-owner event scheduling, transactional dispatch and barrier processing."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, replace

from momentum_research_lab.domain.enums import EventType
from momentum_research_lab.domain.events import EventEnvelope
from momentum_research_lab.domain.identifiers import EventId
from momentum_research_lab.domain.primitives import TimestampNs
from momentum_research_lab.engine.errors import (
    BarrierStateError,
    EventCascadeLimitError,
    InvalidDerivedEventError,
    LateEventError,
    SchedulerProcessingError,
)
from momentum_research_lab.engine.events.dispatcher import EventBus
from momentum_research_lab.engine.events.idempotency import IdempotencyLedger, IdempotencySnapshot
from momentum_research_lab.engine.events.identifiers import event_content_digest
from momentum_research_lab.engine.events.payloads import TimerPayload
from momentum_research_lab.engine.events.results import DispatchResult, DispatchStatus
from momentum_research_lab.engine.scheduler.anomalies import (
    ClockSkewMonitor,
    SchedulerAnomaly,
    SchedulerAnomalyCode,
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
    idempotency: IdempotencySnapshot
    next_ingest_sequence: int
    cascade_depths: tuple[tuple[EventId, int], ...]
    anomalies: tuple[SchedulerAnomaly, ...] = ()
    max_derived_events_per_dispatch: int = 1_000
    max_cascade_depth: int = 100
    max_receive_skew_ns: int | None = None

    def __post_init__(self) -> None:
        if self.schema_version != 1:
            raise ValueError("unsupported scheduler snapshot schema version")
        if not isinstance(self.idempotency, IdempotencySnapshot):
            raise TypeError("scheduler snapshot requires an idempotency ledger snapshot")
        if (
            isinstance(self.next_ingest_sequence, bool)
            or not isinstance(self.next_ingest_sequence, int)
            or self.next_ingest_sequence < 0
        ):
            raise ValueError("next_ingest_sequence must be nonnegative")
        ids = [item[0] for item in self.cascade_depths]
        if len(ids) != len(set(ids)) or any(
            isinstance(depth, bool) or not isinstance(depth, int) or depth < 0
            for _, depth in self.cascade_depths
        ):
            raise ValueError("invalid cascade-depth snapshot")
        if (
            isinstance(self.max_derived_events_per_dispatch, bool)
            or not isinstance(self.max_derived_events_per_dispatch, int)
            or self.max_derived_events_per_dispatch < 1
        ):
            raise ValueError("max_derived_events_per_dispatch must be positive")
        if (
            isinstance(self.max_cascade_depth, bool)
            or not isinstance(self.max_cascade_depth, int)
            or self.max_cascade_depth < 1
        ):
            raise ValueError("max_cascade_depth must be positive")
        if self.max_receive_skew_ns is not None and (
            isinstance(self.max_receive_skew_ns, bool)
            or not isinstance(self.max_receive_skew_ns, int)
            or self.max_receive_skew_ns < 0
        ):
            raise ValueError("max_receive_skew_ns must be nonnegative")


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
        if (
            isinstance(max_derived_events_per_dispatch, bool)
            or not isinstance(max_derived_events_per_dispatch, int)
            or max_derived_events_per_dispatch < 1
            or isinstance(max_cascade_depth, bool)
            or not isinstance(max_cascade_depth, int)
            or max_cascade_depth < 1
        ):
            raise ValueError("derived-event limits must be positive integers")
        if (
            isinstance(next_ingest_sequence, bool)
            or not isinstance(next_ingest_sequence, int)
            or next_ingest_sequence < 0
        ):
            raise ValueError("next_ingest_sequence must be nonnegative")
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
        self._anomalies: list[SchedulerAnomaly] = []
        if snapshot is not None:
            self.clock = SimulationClock.restore(snapshot.clock)
            self.timers = TimerManager.restore(snapshot.timers, queue)
            self.barriers = BarrierCoordinator.restore(snapshot.barriers)
            self.watermarks = WatermarkTracker.restore(snapshot.watermarks)
            self.sequence_monitor = SequenceMonitor.restore(snapshot.sequences)
            self._next_ingest_sequence = snapshot.next_ingest_sequence
            self._cascade_depths = dict(snapshot.cascade_depths)
            self._anomalies = list(snapshot.anomalies)
            self.clock_skew_monitor = ClockSkewMonitor(snapshot.max_receive_skew_ns)

    @property
    def anomalies(self) -> tuple[SchedulerAnomaly, ...]:
        return tuple(self._anomalies)

    def schedule(self, event: EventEnvelope) -> bool:
        if event.barrier_ts_ns is None:
            raise SchedulerProcessingError(
                "scheduled event requires a barrier timestamp",
                context={"event_id": str(event.event_id)},
            )
        current = self.clock.current_time_ns
        if current is not None and event.barrier_ts_ns.value < current.value:
            self._anomalies.append(
                SchedulerAnomaly(
                    SchedulerAnomalyCode.LATE_EVENT,
                    "event arrived behind committed simulation time",
                    event.event_id,
                    event.source_id,
                    observed_at_ns=event.barrier_ts_ns,
                )
            )
            raise LateEventError(
                "late event cannot be inserted into committed simulation history",
                context={
                    "event_id": str(event.event_id),
                    "barrier_ts_ns": event.barrier_ts_ns.value,
                    "simulation_time_ns": current.value,
                },
            )
        if self.watermarks.is_complete_through(event.barrier_ts_ns):
            already_pending = self.queue.contains(event.event_id)
            already_committed = (
                self.event_bus.ledger.duplicate_reason(
                    event.event_id,
                    event.idempotency_key,
                    event_content_digest(event),
                )
                is not None
            )
            if not already_pending and not already_committed:
                self._anomalies.append(
                    SchedulerAnomaly(
                        SchedulerAnomalyCode.LATE_EVENT,
                        "event arrived at or before a proven completeness boundary",
                        event.event_id,
                        event.source_id,
                        observed_at_ns=event.barrier_ts_ns,
                    )
                )
                raise LateEventError(
                    "event is late relative to a proven source or dataset watermark",
                    context={
                        "event_id": str(event.event_id),
                        "barrier_ts_ns": event.barrier_ts_ns.value,
                    },
                )
        assigned = (
            event
            if event.ingest_sequence is not None
            else replace(event, ingest_sequence=self._next_ingest_sequence)
        )
        inserted = self.queue.put(assigned).value == "INSERTED"
        if inserted:
            self._next_ingest_sequence = max(
                self._next_ingest_sequence, (assigned.ingest_sequence or 0) + 1
            )
        return inserted

    def submit_for_replay(self, event: EventEnvelope) -> bool:
        """Replay insertion is allowed only on a scheduler restored before the event."""
        return self.schedule(event)

    def schedule_timer(
        self,
        timer_id: str,
        scheduled_at_ns: TimestampNs,
        *,
        source_priority: int = 0,
        recurrence_interval_ns: int | None = None,
        recurrence_count: int = 0,
        before_commit: Callable[[EventEnvelope], None] | None = None,
    ) -> EventEnvelope:
        """Schedule a timer using the next deterministic internal ingestion sequence."""
        current = self.clock.current_time_ns
        if current is not None and scheduled_at_ns.value < current.value:
            self._anomalies.append(
                SchedulerAnomaly(
                    SchedulerAnomalyCode.LATE_EVENT,
                    "timer was scheduled behind committed simulation time",
                    source_id=self.timers.source_id,
                    observed_at_ns=scheduled_at_ns,
                )
            )
            raise LateEventError(
                "timer cannot be scheduled before the committed simulation position",
                context={"timer_id": timer_id, "scheduled_at_ns": scheduled_at_ns.value},
            )
        if self.watermarks.is_complete_through(scheduled_at_ns):
            self._anomalies.append(
                SchedulerAnomaly(
                    SchedulerAnomalyCode.LATE_EVENT,
                    "timer was scheduled at or before a proven completeness boundary",
                    source_id=self.timers.source_id,
                    observed_at_ns=scheduled_at_ns,
                )
            )
            raise LateEventError(
                "timer cannot be scheduled at or before a proven completeness boundary",
                context={"timer_id": timer_id, "scheduled_at_ns": scheduled_at_ns.value},
            )
        event = self.timers.schedule(
            timer_id,
            scheduled_at_ns,
            ingest_sequence=self._next_ingest_sequence,
            source_priority=source_priority,
            recurrence_interval_ns=recurrence_interval_ns,
            recurrence_count=recurrence_count,
            before_commit=before_commit,
        )
        self._next_ingest_sequence += 1
        return event

    def cancel_timer(self, timer_id: str) -> bool:
        return self.timers.cancel(timer_id)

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
        dispatch: DispatchResult | None = None
        try:
            current = self.clock.current_time_ns
            if event.barrier_ts_ns is None:
                raise SchedulerProcessingError(
                    "queued event has no barrier timestamp",
                    context={"event_id": str(event.event_id)},
                )
            if current is not None and event.barrier_ts_ns.value < current.value:
                self._anomalies.append(
                    SchedulerAnomaly(
                        SchedulerAnomalyCode.LATE_EVENT,
                        "queued event is earlier than the committed simulation position",
                        event.event_id,
                        event.source_id,
                        observed_at_ns=event.barrier_ts_ns,
                    )
                )
                raise LateEventError(
                    "queued event is earlier than the committed simulation position",
                    context={"event_id": str(event.event_id)},
                )
            dispatch = self.event_bus.dispatch(event)
            if dispatch.status is DispatchStatus.DUPLICATE:
                self.queue.mark_processed(event)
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
                    if (
                        child.barrier_ts_ns is None
                        or child.barrier_ts_ns.value < event.barrier_ts_ns.value
                    ):
                        raise InvalidDerivedEventError(
                            "derived event cannot be scheduled before its causal parent",
                            context={
                                "parent_event_id": str(event.event_id),
                                "derived_event_id": str(child.event_id),
                            },
                        )
                    child = replace(
                        child,
                        ingest_sequence=next_ingest_sequence,
                        derived_event_ordinal=ordinal,
                    )
                    next_ingest_sequence += 1
                    duplicate_reason = self.event_bus.ledger.duplicate_reason(
                        child.event_id,
                        child.idempotency_key,
                        event_content_digest(child),
                    )
                    if duplicate_reason is None:
                        children.append(child)
            timer_next_event: EventEnvelope | None = None
            if event.event_type is EventType.TIMER_FIRED and isinstance(
                event.payload, TimerPayload
            ):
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
            self.queue.mark_processed(event)
            self._next_ingest_sequence = next_ingest_sequence
            for child in children:
                if (
                    child.causation_id == event.event_id
                    and child.event_type is not EventType.TIMER_FIRED
                ):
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
            if dispatch is not None and dispatch.status is DispatchStatus.PREPARED:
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
        current = self.clock.current_time_ns
        if current is not None and boundary.value < current.value:
            raise LateEventError(
                "barrier boundary cannot precede committed simulation time",
                context={
                    "boundary_ns": boundary.value,
                    "simulation_time_ns": current.value,
                },
            )
        try:
            barrier = self.barriers.get(barrier_id)
        except BarrierStateError:
            barrier = self.barriers.create(barrier_id, boundary)
        if barrier.boundary != boundary or barrier.status is not BarrierStatus.OPEN:
            raise BarrierStateError(
                "existing barrier cannot be resumed with a different boundary or terminal state",
                context={"barrier_id": barrier_id, "status": barrier.status.value},
            )
        steps: list[SchedulerStep] = []
        try:
            while True:
                step = self.process_next(commit, through=boundary)
                if step is None:
                    break
                self.barriers.record_processed(barrier_id, step.event)
                steps.append(step)
            completed = self.barriers.try_complete(barrier_id, self.queue, self.watermarks)
            if completed.status is BarrierStatus.COMPLETED:
                self.clock.advance_to(boundary)
            return tuple(steps)
        except Exception as exc:
            self.barriers.fail(barrier_id, str(exc) or type(exc).__name__)
            raise

    def try_complete_barrier(self, barrier_id: str) -> BarrierStatus:
        """Re-evaluate an open barrier after new watermark or dataset-completeness evidence."""
        barrier = self.barriers.get(barrier_id)
        if barrier.status is not BarrierStatus.OPEN:
            return barrier.status
        status = self.barriers.try_complete(barrier_id, self.queue, self.watermarks).status
        if status is BarrierStatus.COMPLETED:
            self.clock.advance_to(barrier.boundary)
        return status

    def mark_dataset_complete_through(self, boundary: TimestampNs) -> None:
        self.watermarks.mark_dataset_complete_through(boundary)

    def _observe_anomalies(self, event: EventEnvelope) -> tuple[SchedulerAnomaly, ...]:
        anomalies: list[SchedulerAnomaly] = []
        sequence = self.sequence_monitor.observe(event)
        if sequence is not None:
            anomalies.append(sequence)
        skew = self.clock_skew_monitor.observe(event)
        if skew is not None:
            anomalies.append(skew)
        self._anomalies.extend(anomalies)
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
            self.event_bus.ledger.snapshot(),
            self._next_ingest_sequence,
            tuple(sorted(self._cascade_depths.items(), key=lambda item: str(item[0]))),
            tuple(self._anomalies),
            self.max_derived_events_per_dispatch,
            self.max_cascade_depth,
            self.clock_skew_monitor.max_receive_skew_ns,
        )

    @classmethod
    def restore(
        cls,
        snapshot: SchedulerSnapshot,
        event_bus: EventBus,
        queue: EventQueue,
    ) -> EventScheduler:
        if not isinstance(snapshot, SchedulerSnapshot):
            raise TypeError("snapshot must be a SchedulerSnapshot")
        restored_queue = EventQueue.restore(
            snapshot.queue, queue.registry, max_pending=queue.max_pending
        )
        queued_ids = {item.event_id for item in restored_queue.pending_events}
        active_timer_ids = {item.event_id for item in snapshot.timers.states}
        if not active_timer_ids.issubset(queued_ids):
            raise SchedulerProcessingError(
                "scheduler snapshot has active timers missing from its event queue",
                context={
                    "missing_timer_events": sorted(
                        str(item) for item in active_timer_ids - queued_ids
                    )
                },
            )
        restored_bus = EventBus(event_bus.registry, IdempotencyLedger.restore(snapshot.idempotency))
        for registration in event_bus._handlers.values():
            restored_bus.register_handler(registration)
        return cls(
            restored_bus,
            restored_queue,
            max_derived_events_per_dispatch=snapshot.max_derived_events_per_dispatch,
            max_cascade_depth=snapshot.max_cascade_depth,
            snapshot=snapshot,
        )
