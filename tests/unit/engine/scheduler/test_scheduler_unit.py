"""Adversarial unit tests for the deterministic scheduler subsystem."""

from __future__ import annotations

import pytest

from momentum_research_lab.domain.enums import EventType
from momentum_research_lab.domain.events import EVENT_ENVELOPE_SCHEMA_VERSION, EventEnvelope
from momentum_research_lab.domain.identifiers import EventId, SourceId
from momentum_research_lab.domain.primitives import TimestampNs
from momentum_research_lab.engine.errors import (
    ClockRegressionError,
    LateEventError,
    OrderingConflictError,
)
from momentum_research_lab.engine.events.dispatcher import EventBus
from momentum_research_lab.engine.events.handlers import HandlerRegistration
from momentum_research_lab.engine.events.payloads import SystemPayload, TimerPayload
from momentum_research_lab.engine.events.registry import build_default_event_registry
from momentum_research_lab.engine.events.results import DispatchStatus, HandlerResult
from momentum_research_lab.engine.scheduler import (
    BarrierStatus,
    ClockSkewMonitor,
    EventOrderingKey,
    EventQueue,
    EventScheduler,
    SequenceMonitor,
    SimulationClock,
    WatermarkTracker,
)

SOURCE = SourceId("scheduler-tests")
REGISTRY = build_default_event_registry()


def make_event(
    event_id: str,
    barrier_ns: int,
    *,
    priority: int = 0,
    sequence: int | None = None,
    record_ordinal: int | None = None,
    ingest_sequence: int = 0,
    event_type: EventType = EventType.REPLAY_STARTED,
    payload: object | None = None,
    source_id: SourceId = SOURCE,
    correlation_id: EventId | None = None,
    causation_id: EventId | None = None,
) -> EventEnvelope:
    return EventEnvelope(
        event_id=EventId(event_id),
        event_type=event_type,
        source_id=source_id,
        ingest_ts_ns=TimestampNs(barrier_ns),
        schema_version=EVENT_ENVELOPE_SCHEMA_VERSION,
        payload=SystemPayload("replay") if payload is None else payload,
        source_sequence=sequence,
        source_priority=priority,
        source_record_ordinal=record_ordinal,
        ingest_sequence=ingest_sequence,
        available_at_ns=TimestampNs(barrier_ns),
        barrier_ts_ns=TimestampNs(barrier_ns),
        correlation_id=correlation_id,
        causation_id=causation_id,
        producer_category="timer" if event_type is EventType.TIMER_FIRED else "system",
    )


def make_scheduler(
    *,
    handler: object | None = None,
    max_pending: int = 100,
    max_derived_events_per_dispatch: int = 10,
    max_cascade_depth: int = 10,
) -> EventScheduler:
    registry = build_default_event_registry()
    bus = EventBus(registry)
    if handler is not None:
        bus.register_handler(handler)  # type: ignore[arg-type]
    queue = EventQueue(registry, max_pending=max_pending)
    return EventScheduler(
        bus,
        queue,
        max_derived_events_per_dispatch=max_derived_events_per_dispatch,
        max_cascade_depth=max_cascade_depth,
    )


def test_ordering_key_preserves_primary_tuple_and_explicit_ties() -> None:
    earlier = make_event("earlier", 10, priority=1, sequence=4, ingest_sequence=9)
    lower_priority = make_event("priority", 10, priority=0, sequence=9, ingest_sequence=8)
    lower_sequence = make_event("sequence", 10, priority=1, sequence=3, ingest_sequence=7)
    assert EventOrderingKey.from_event(lower_priority) < EventOrderingKey.from_event(earlier)
    assert EventOrderingKey.from_event(lower_sequence) < EventOrderingKey.from_event(earlier)


def test_missing_source_sequence_remains_missing_and_sorts_after_present() -> None:
    present = make_event("present", 10, sequence=0, ingest_sequence=1)
    missing = make_event("missing", 10, ingest_sequence=2)
    assert EventOrderingKey.from_event(present) < EventOrderingKey.from_event(missing)
    assert missing.source_sequence is None


def test_queue_order_is_independent_of_physical_insertion_order() -> None:
    events = [
        make_event("c", 30, ingest_sequence=3),
        make_event("a", 10, ingest_sequence=1),
        make_event("b", 20, ingest_sequence=2),
    ]
    first = EventQueue(REGISTRY)
    second = EventQueue(REGISTRY)
    for event in events:
        first.put(event)
    for event in reversed(events):
        second.put(event)
    assert [item.event_id for item in first.pending_events] == [
        item.event_id for item in second.pending_events
    ]


def test_queue_rejects_distinct_events_with_identical_complete_keys() -> None:
    queue = EventQueue(REGISTRY)
    queue.put(make_event("first", 10, ingest_sequence=1))
    with pytest.raises(OrderingConflictError):
        queue.put(make_event("second", 10, ingest_sequence=1))


def test_queue_snapshot_round_trip_preserves_order() -> None:
    queue = EventQueue(REGISTRY)
    queue.put(make_event("second", 20, ingest_sequence=2))
    queue.put(make_event("first", 10, ingest_sequence=1))
    restored = EventQueue.restore(queue.snapshot(), REGISTRY)
    assert [item.event_id for item in restored.pending_events] == [
        EventId("first"),
        EventId("second"),
    ]


def test_simulation_clock_is_monotonic_and_restorable() -> None:
    clock = SimulationClock()
    clock.advance_event(make_event("first", 10))
    restored = SimulationClock.restore(clock.snapshot())
    assert restored.current_time_ns == TimestampNs(10)
    assert restored.last_event_id == EventId("first")
    with pytest.raises(ClockRegressionError):
        restored.advance_to(TimestampNs(9))


def test_watermark_requires_explicit_source_or_dataset_completeness() -> None:
    watermarks = WatermarkTracker()
    assert not watermarks.is_complete_through(TimestampNs(10))
    watermarks.mark_dataset_complete_through(TimestampNs(10))
    assert watermarks.is_complete_through(TimestampNs(10))


def test_sequence_monitor_reports_gaps_and_never_fills_missing_sequence() -> None:
    monitor = SequenceMonitor()
    assert monitor.observe(make_event("s10", 10, sequence=10)) is None
    assert monitor.observe(make_event("missing", 11)) is None
    anomaly = monitor.observe(make_event("s12", 12, sequence=12))
    assert anomaly is not None
    assert anomaly.code.value == "GAP_DETECTED"


def test_clock_skew_monitor_only_reports_configured_excess() -> None:
    monitor = ClockSkewMonitor(max_receive_skew_ns=5)
    event = EventEnvelope(
        event_id=EventId("skew"),
        event_type=EventType.REPLAY_STARTED,
        source_id=SOURCE,
        ingest_ts_ns=TimestampNs(20),
        schema_version=2,
        payload=SystemPayload("replay"),
        exchange_ts_ns=TimestampNs(10),
        recv_ts_ns=TimestampNs(18),
        available_at_ns=TimestampNs(18),
        barrier_ts_ns=TimestampNs(18),
        ingest_sequence=1,
        producer_category="system",
    )
    anomaly = monitor.observe(event)
    assert anomaly is not None
    assert anomaly.code.value == "CLOCK_DRIFT"


def test_scheduler_commits_in_order_and_respects_barrier_boundary() -> None:
    seen: list[str] = []
    handler = HandlerRegistration(
        "record",
        frozenset({EventType.REPLAY_STARTED}),
        0,
        lambda event: seen.append(str(event.event_id)) or HandlerResult("record"),
    )
    scheduler = make_scheduler(handler=handler)
    scheduler.schedule(make_event("later", 20, ingest_sequence=2))
    scheduler.schedule(make_event("earlier", 10, ingest_sequence=1))
    first = scheduler.process_next(lambda _: None, through=TimestampNs(10))
    assert first is not None and first.event.event_id == EventId("earlier")
    assert scheduler.process_next(lambda _: None, through=TimestampNs(10)) is None
    assert seen == ["earlier"]
    assert scheduler.queue.peek().event_id == EventId("later")


def test_scheduler_rejects_late_events_after_committed_time() -> None:
    scheduler = make_scheduler(
        handler=HandlerRegistration(
            "record",
            frozenset({EventType.REPLAY_STARTED}),
            0,
            lambda _: HandlerResult("record"),
        )
    )
    scheduler.schedule(make_event("first", 10, ingest_sequence=1))
    scheduler.process_next(lambda _: None)
    with pytest.raises(LateEventError):
        scheduler.schedule(make_event("late", 9, ingest_sequence=2))


def test_coordinator_failure_aborts_idempotency_and_requeues_event() -> None:
    scheduler = make_scheduler(
        handler=HandlerRegistration(
            "record",
            frozenset({EventType.REPLAY_STARTED}),
            0,
            lambda _: HandlerResult("record"),
        )
    )
    event = make_event("retry", 10, ingest_sequence=1)
    scheduler.schedule(event)
    with pytest.raises(RuntimeError):
        scheduler.process_next(lambda _: (_ for _ in ()).throw(RuntimeError("abort")))
    assert scheduler.queue.contains(event.event_id)
    result = scheduler.process_next(lambda _: None)
    assert result is not None and result.dispatch.status is DispatchStatus.PREPARED


def test_handler_derived_events_receive_deterministic_ordinals_and_ingest_sequences() -> None:
    child = make_event(
        "child",
        10,
        ingest_sequence=0,
        correlation_id=EventId("parent"),
        causation_id=EventId("parent"),
    )
    scheduler = make_scheduler(
        handler=HandlerRegistration(
            "derive",
            frozenset({EventType.REPLAY_STARTED}),
            0,
            lambda _: HandlerResult("derive", derived_events=(child,)),
        )
    )
    scheduler.schedule(make_event("parent", 10, ingest_sequence=1))
    result = scheduler.process_next(lambda _: None)
    assert result is not None and result.derived_events_enqueued == 1
    queued = scheduler.queue.peek()
    assert queued is not None
    assert queued.derived_event_ordinal == 1
    assert queued.ingest_sequence == 2


def test_timer_recurrence_is_queued_only_after_successful_firing_commit() -> None:
    scheduler = make_scheduler(
        handler=HandlerRegistration(
            "timer-handler",
            frozenset({EventType.TIMER_FIRED}),
            0,
            lambda _: HandlerResult("timer-handler"),
        )
    )
    first = scheduler.schedule_timer(
        "heartbeat",
        TimestampNs(5),
        recurrence_interval_ns=5,
        recurrence_count=1,
    )
    with pytest.raises(RuntimeError):
        scheduler.process_next(lambda _: (_ for _ in ()).throw(RuntimeError("abort")))
    assert scheduler.queue.contains(first.event_id)
    assert len(scheduler.queue) == 1
    scheduler.process_next(lambda _: None)
    assert len(scheduler.queue) == 1
    next_event = scheduler.queue.peek()
    assert next_event is not None
    assert isinstance(next_event.payload, TimerPayload)
    assert next_event.payload.recurrence_index == 1
    scheduler.process_next(lambda _: None)
    assert len(scheduler.queue) == 0
    assert scheduler.timers.snapshot().states == ()


def test_barrier_completes_only_after_queue_and_dataset_boundary_are_complete() -> None:
    scheduler = make_scheduler(
        handler=HandlerRegistration(
            "record",
            frozenset({EventType.REPLAY_STARTED}),
            0,
            lambda _: HandlerResult("record"),
        )
    )
    scheduler.schedule(make_event("one", 10, ingest_sequence=1))
    steps = scheduler.process_barrier("barrier-10", TimestampNs(10), lambda _: None)
    assert len(steps) == 1
    assert scheduler.barriers.get("barrier-10").status is BarrierStatus.OPEN
    scheduler.mark_dataset_complete_through(TimestampNs(10))
    assert scheduler.try_complete_barrier("barrier-10") is BarrierStatus.COMPLETED


def test_scheduler_snapshot_restores_queue_clock_timer_and_watermark_state() -> None:
    scheduler = make_scheduler(
        handler=HandlerRegistration(
            "record",
            frozenset({EventType.REPLAY_STARTED}),
            0,
            lambda _: HandlerResult("record"),
        )
    )
    scheduler.schedule(make_event("pending", 20, ingest_sequence=3))
    scheduler.schedule_timer("future", TimestampNs(30))
    snapshot = scheduler.snapshot()
    restored = EventScheduler.restore(
        snapshot,
        scheduler.event_bus,
        scheduler.queue,
    )
    assert restored.clock.current_time_ns is None
    assert len(restored.queue) == 2
    assert restored.timers.snapshot() == snapshot.timers


def test_snapshot_contracts_reject_invalid_versions_and_duplicates() -> None:
    from momentum_research_lab.engine.scheduler.barrier import (
        BarrierCoordinatorSnapshot,
        SimulationBarrier,
    )
    from momentum_research_lab.engine.scheduler.clock import SimulationClockSnapshot
    from momentum_research_lab.engine.scheduler.event_queue import EventQueueSnapshot
    from momentum_research_lab.engine.scheduler.scheduler import SchedulerSnapshot
    from momentum_research_lab.engine.scheduler.timers import TimerSnapshot
    from momentum_research_lab.engine.scheduler.watermark import WatermarkSnapshot

    event = make_event("snapshot-duplicate", 10)
    with pytest.raises(ValueError):
        EventQueueSnapshot(3, ())
    with pytest.raises(ValueError):
        EventQueueSnapshot(2, (event, event))
    with pytest.raises(ValueError):
        SimulationClockSnapshot(2, None, None, 0)
    with pytest.raises(ValueError):
        SimulationClockSnapshot(1, -1, None, 0)
    with pytest.raises(ValueError):
        SimulationClockSnapshot(1, None, None, True)
    with pytest.raises(ValueError):
        BarrierCoordinatorSnapshot(2, ())
    with pytest.raises(ValueError):
        BarrierCoordinatorSnapshot(1, (SimulationBarrier("b", TimestampNs(1)),) * 2)
    with pytest.raises(ValueError):
        TimerSnapshot(2, (), ())
    with pytest.raises(ValueError):
        WatermarkSnapshot(2, (), (), 0, None)
    snapshot = EventScheduler(make_scheduler().event_bus, EventQueue(REGISTRY)).snapshot()
    with pytest.raises(ValueError):
        SchedulerSnapshot(
            2,
            snapshot.queue,
            snapshot.clock,
            snapshot.timers,
            snapshot.barriers,
            snapshot.watermarks,
            snapshot.sequences,
            snapshot.idempotency,
            0,
            (),
        )


def test_ordering_key_rejects_missing_barrier_and_ingest_sequence() -> None:
    from momentum_research_lab.engine.errors import InvalidSchedulerEventError

    missing_barrier = EventEnvelope(
        event_id=EventId("no-barrier"),
        event_type=EventType.REPLAY_STARTED,
        source_id=SOURCE,
        ingest_ts_ns=TimestampNs(1),
        schema_version=2,
        payload=SystemPayload("replay"),
        ingest_sequence=1,
        producer_category="system",
    )
    with pytest.raises(InvalidSchedulerEventError):
        EventOrderingKey.from_event(missing_barrier)
    missing_ingest = make_event("no-ingest", 1)
    missing_ingest = EventEnvelope(
        event_id=missing_ingest.event_id,
        event_type=missing_ingest.event_type,
        source_id=missing_ingest.source_id,
        ingest_ts_ns=missing_ingest.ingest_ts_ns,
        schema_version=missing_ingest.schema_version,
        payload=missing_ingest.payload,
        available_at_ns=missing_ingest.available_at_ns,
        barrier_ts_ns=missing_ingest.barrier_ts_ns,
        producer_category="system",
    )
    with pytest.raises(InvalidSchedulerEventError):
        EventOrderingKey.from_event(missing_ingest)


def test_queue_rejects_invalid_capacity_snapshot_and_unregistered_schema() -> None:
    from momentum_research_lab.engine.errors import (
        EventSchemaError,
        QueueCapacityExceededError,
    )
    from momentum_research_lab.engine.scheduler.event_queue import EventQueueSnapshot

    with pytest.raises(ValueError):
        EventQueue(REGISTRY, max_pending=0)
    event = make_event("capacity", 1, ingest_sequence=1)
    second = make_event("capacity-second", 2, ingest_sequence=2)
    with pytest.raises(QueueCapacityExceededError):
        EventQueue(REGISTRY, max_pending=1, snapshot=EventQueueSnapshot(2, (event, second)))
    invalid = make_event("invalid-schema", 1, event_type=EventType.BAR_CLOSE)
    with pytest.raises(EventSchemaError):
        EventQueue(REGISTRY).put(invalid)


def test_queue_batch_idempotency_conflict_capacity_pop_and_remove() -> None:
    from dataclasses import replace

    from momentum_research_lab.engine.errors import (
        IdempotencyConflictError,
        QueueCapacityExceededError,
    )
    from momentum_research_lab.engine.scheduler.event_queue import QueueInsertStatus

    queue = EventQueue(REGISTRY, max_pending=2)
    first = make_event("batch-a", 10, ingest_sequence=1)
    assert queue.put_batch((first, first)) == (
        QueueInsertStatus.INSERTED,
        QueueInsertStatus.DUPLICATE,
    )
    with pytest.raises(IdempotencyConflictError):
        queue.validate_batch((replace(first, payload=SystemPayload("changed")),))
    second = make_event("batch-b", 20, ingest_sequence=2)
    with pytest.raises(QueueCapacityExceededError):
        queue.validate_batch((second, make_event("batch-c", 30, ingest_sequence=3)))
    queue.put(second)
    assert queue.pop_eligible(TimestampNs(9)) is None
    assert queue.pop_eligible(TimestampNs(10)) == first
    assert queue.contains(second.event_id)
    assert queue.remove(second.event_id)
    assert not queue.remove(second.event_id)
    assert not queue.contains(second.event_id)
    assert queue.pop() is None


def test_queue_rejects_order_key_conflict_inside_batch() -> None:
    from momentum_research_lab.engine.errors import OrderingConflictError

    queue = EventQueue(REGISTRY)
    first = make_event("batch-first", 10, ingest_sequence=1)
    second = make_event("batch-second", 10, ingest_sequence=1)
    with pytest.raises(OrderingConflictError):
        queue.validate_batch((first, second))


def test_clock_snapshot_validation_and_event_without_barrier() -> None:
    from momentum_research_lab.engine.errors import InvalidSchedulerEventError
    from momentum_research_lab.engine.scheduler.clock import SimulationClockSnapshot

    with pytest.raises(ValueError):
        SimulationClockSnapshot(1, True, None, 0)
    with pytest.raises(ValueError):
        SimulationClockSnapshot(1, None, None, -1)
    event = EventEnvelope(
        event_id=EventId("clock-no-barrier"),
        event_type=EventType.REPLAY_STARTED,
        source_id=SOURCE,
        ingest_ts_ns=TimestampNs(1),
        schema_version=2,
        payload=SystemPayload("replay"),
        producer_category="system",
    )
    with pytest.raises(InvalidSchedulerEventError):
        SimulationClock().advance_event(event)


def test_sequence_monitor_detects_repeat_crossing_and_snapshot_validation() -> None:
    from momentum_research_lab.engine.scheduler.anomalies import (
        SchedulerAnomalyCode,
        SequenceMonitorSnapshot,
    )

    monitor = SequenceMonitor()
    assert monitor.observe(make_event("seq-10", 10, sequence=10)) is None
    repeated = monitor.observe(make_event("seq-10-repeat", 11, sequence=10))
    assert repeated is not None and repeated.code is SchedulerAnomalyCode.NON_MONOTONIC_SEQUENCE
    crossed = monitor.observe(make_event("seq-9", 12, sequence=9))
    assert crossed is not None and crossed.code is SchedulerAnomalyCode.CROSSED_EVENT_ORDER
    restored = SequenceMonitor.restore(monitor.snapshot())
    assert restored.snapshot() == monitor.snapshot()
    with pytest.raises(ValueError):
        SequenceMonitorSnapshot(2, ())
    with pytest.raises(ValueError):
        SequenceMonitorSnapshot(1, ((SOURCE, 1), (SOURCE, 2)))
    with pytest.raises(ValueError):
        SequenceMonitorSnapshot(1, ((SOURCE, -1),))


def test_clock_skew_monitor_validates_tolerance_and_ignores_unavailable_clocks() -> None:
    from momentum_research_lab.engine.scheduler.anomalies import ClockSkewMonitor

    with pytest.raises(ValueError):
        ClockSkewMonitor(-1)
    assert ClockSkewMonitor().observe(make_event("no-skew", 1)) is None
    assert ClockSkewMonitor(5).observe(make_event("no-clock-pair", 1)) is None
    event = EventEnvelope(
        event_id=EventId("within-skew"),
        event_type=EventType.REPLAY_STARTED,
        source_id=SOURCE,
        ingest_ts_ns=TimestampNs(20),
        schema_version=2,
        payload=SystemPayload("replay"),
        exchange_ts_ns=TimestampNs(10),
        recv_ts_ns=TimestampNs(15),
        available_at_ns=TimestampNs(15),
        barrier_ts_ns=TimestampNs(15),
        ingest_sequence=1,
        producer_category="system",
    )
    assert ClockSkewMonitor(5).observe(event) is None


def test_watermark_validation_monotonicity_and_restore() -> None:
    from momentum_research_lab.engine.errors import WatermarkError
    from momentum_research_lab.engine.scheduler.watermark import WatermarkSnapshot

    a, b = SourceId("watermark-a"), SourceId("watermark-b")
    with pytest.raises(ValueError):
        WatermarkSnapshot(2, (), (), 0, None)
    with pytest.raises(ValueError):
        WatermarkSnapshot(1, (a, a), (), 0, None)
    with pytest.raises(ValueError):
        WatermarkSnapshot(1, (a,), ((a, TimestampNs(1)), (a, TimestampNs(2))), 0, None)
    with pytest.raises(ValueError):
        WatermarkSnapshot(1, (a,), ((b, TimestampNs(1)),), 0, None)
    with pytest.raises(ValueError):
        WatermarkSnapshot(1, (), (), -1, None)
    with pytest.raises(ValueError):
        WatermarkTracker((a, a))
    with pytest.raises(ValueError):
        WatermarkTracker((a,), allowed_lateness_ns=-1)
    tracker = WatermarkTracker((a, b), allowed_lateness_ns=2)
    with pytest.raises(WatermarkError):
        tracker.advance(SourceId("unknown"), TimestampNs(10))
    tracker.advance(a, TimestampNs(12))
    assert not tracker.is_complete_through(TimestampNs(10))
    tracker.advance(b, TimestampNs(12))
    assert tracker.is_complete_through(TimestampNs(10))
    with pytest.raises(WatermarkError):
        tracker.advance(a, TimestampNs(11))
    tracker.mark_dataset_complete_through(TimestampNs(20))
    with pytest.raises(WatermarkError):
        tracker.mark_dataset_complete_through(TimestampNs(19))
    assert WatermarkTracker.restore(tracker.snapshot()).snapshot() == tracker.snapshot()


def test_barrier_state_transitions_and_completeness_gates() -> None:
    from momentum_research_lab.engine.errors import BarrierStateError
    from momentum_research_lab.engine.scheduler.barrier import (
        BarrierCoordinator,
        BarrierCoordinatorSnapshot,
        BarrierStatus,
        SimulationBarrier,
    )

    with pytest.raises(ValueError):
        SimulationBarrier("", TimestampNs(1))
    with pytest.raises(ValueError):
        SimulationBarrier("bad-count", TimestampNs(1), processed_event_count=-1)
    with pytest.raises(ValueError):
        SimulationBarrier("failed-no-reason", TimestampNs(1), status=BarrierStatus.FAILED)
    with pytest.raises(ValueError):
        SimulationBarrier("open-with-reason", TimestampNs(1), failure_reason="not allowed")
    coordinator = BarrierCoordinator()
    with pytest.raises(BarrierStateError):
        coordinator.get("missing")
    barrier = coordinator.create("barrier", TimestampNs(10))
    with pytest.raises(BarrierStateError):
        coordinator.create("barrier", TimestampNs(10))
    queue = EventQueue(REGISTRY)
    queue.put(make_event("eligible", 10, ingest_sequence=1))
    watermarks = WatermarkTracker()
    assert coordinator.try_complete("barrier", queue, watermarks).status is BarrierStatus.OPEN
    with pytest.raises(BarrierStateError):
        coordinator.record_processed("barrier", make_event("too-late", 11, ingest_sequence=2))
    coordinator.record_processed("barrier", queue.pop())
    assert coordinator.try_complete("barrier", queue, watermarks).status is BarrierStatus.OPEN
    watermarks.mark_dataset_complete_through(TimestampNs(10))
    assert coordinator.try_complete("barrier", queue, watermarks).status is BarrierStatus.COMPLETED
    with pytest.raises(BarrierStateError):
        coordinator.cancel("barrier")
    with pytest.raises(ValueError):
        BarrierCoordinatorSnapshot(2, ())
    with pytest.raises(ValueError):
        BarrierCoordinatorSnapshot(1, (barrier, barrier))


def test_barrier_fail_and_cancel_are_terminal() -> None:
    from momentum_research_lab.engine.errors import BarrierStateError
    from momentum_research_lab.engine.scheduler.barrier import BarrierCoordinator, BarrierStatus

    coordinator = BarrierCoordinator()
    coordinator.create("fail", TimestampNs(1))
    with pytest.raises(ValueError):
        coordinator.fail("fail", " ")
    failed = coordinator.fail("fail", "source failure")
    assert failed.status is BarrierStatus.FAILED
    with pytest.raises(BarrierStateError):
        coordinator.fail("fail", "again")
    coordinator.create("cancel", TimestampNs(2))
    cancelled = coordinator.cancel("cancel")
    assert cancelled.status is BarrierStatus.CANCELLED


def test_timer_validation_cancel_and_snapshot_restore() -> None:
    from momentum_research_lab.engine.errors import TimerError
    from momentum_research_lab.engine.scheduler.timers import (
        TimerManager,
        TimerSnapshot,
        TimerState,
    )

    with pytest.raises(ValueError):
        TimerState(
            "",
            EventId("timer"),
            TimestampNs(1),
            None,
            0,
            0,
            0,
            0,
            EventId("timer"),
            None,
        )
    with pytest.raises(ValueError):
        TimerState(
            "bad-interval",
            EventId("timer"),
            TimestampNs(1),
            0,
            0,
            0,
            0,
            0,
            EventId("timer"),
            None,
        )
    with pytest.raises(ValueError):
        TimerState(
            "bad-count",
            EventId("timer"),
            TimestampNs(1),
            None,
            1,
            0,
            0,
            0,
            EventId("timer"),
            None,
        )
    with pytest.raises(ValueError):
        TimerState(
            "bad-index",
            EventId("timer"),
            TimestampNs(1),
            None,
            0,
            -1,
            0,
            0,
            EventId("timer"),
            None,
        )
    with pytest.raises(ValueError):
        TimerSnapshot(2, (), ())
    with pytest.raises(ValueError):
        TimerSnapshot(1, (), ("dup", "dup"))
    state = TimerState(
        "active",
        EventId("active-event"),
        TimestampNs(1),
        None,
        0,
        0,
        0,
        1,
        EventId("active-event"),
        None,
    )
    with pytest.raises(ValueError):
        TimerSnapshot(1, (state,), ())
    scheduler = make_scheduler()
    manager = TimerManager(scheduler.queue)
    with pytest.raises(TimerError):
        manager.schedule("", TimestampNs(1), ingest_sequence=1)
    with pytest.raises(TimerError):
        manager.schedule("bad-count", TimestampNs(1), ingest_sequence=1, recurrence_count=1)
    with pytest.raises(TimerError):
        manager.schedule(
            "bad-interval", TimestampNs(1), ingest_sequence=1, recurrence_interval_ns=0
        )
    with pytest.raises(TimerError):
        manager.schedule("bad-seq", TimestampNs(1), ingest_sequence=-1)
    timer = manager.schedule("cancel-me", TimestampNs(5), ingest_sequence=2)
    assert not manager.cancel("missing")
    assert manager.cancel("cancel-me")
    assert not scheduler.queue.contains(timer.event_id)
    restored = TimerManager.restore(manager.snapshot(), scheduler.queue)
    assert restored.snapshot() == manager.snapshot()


def test_timer_plan_commit_and_invalid_firing_contracts() -> None:
    from momentum_research_lab.engine.errors import TimerError
    from momentum_research_lab.engine.scheduler.timers import TimerManager

    scheduler = make_scheduler()
    manager = TimerManager(scheduler.queue)
    one_shot = manager.schedule("one-shot", TimestampNs(5), ingest_sequence=1)
    assert manager.plan_next(one_shot, next_ingest_sequence=2) is None
    manager.commit_fired(one_shot, None)
    assert manager.snapshot().states == ()
    recurring = manager.schedule(
        "recurring",
        TimestampNs(10),
        ingest_sequence=3,
        recurrence_interval_ns=5,
        recurrence_count=1,
    )
    next_event = manager.plan_next(recurring, next_ingest_sequence=4)
    assert next_event is not None
    with pytest.raises(TimerError):
        manager.commit_fired(recurring, make_event("wrong-next", 20, ingest_sequence=5))
    manager.commit_fired(recurring, next_event)
    assert scheduler.queue.contains(next_event.event_id)
    with pytest.raises(TimerError):
        manager.plan_next(recurring, next_ingest_sequence=5)


def test_scheduler_configuration_validation_and_automatic_ingest_sequence() -> None:
    with pytest.raises(ValueError):
        EventScheduler(
            make_scheduler().event_bus,
            EventQueue(REGISTRY),
            max_derived_events_per_dispatch=0,
        )
    with pytest.raises(ValueError):
        EventScheduler(make_scheduler().event_bus, EventQueue(REGISTRY), max_cascade_depth=0)
    with pytest.raises(ValueError):
        EventScheduler(make_scheduler().event_bus, EventQueue(REGISTRY), next_ingest_sequence=-1)
    scheduler = make_scheduler()
    event = make_event("auto-sequence", 1)
    assert event.ingest_sequence == 0
    assert scheduler.schedule(event)
    assert scheduler.queue.peek().ingest_sequence == 0


def test_scheduler_duplicate_delivery_is_idempotent_and_empty_step_is_none() -> None:
    scheduler = make_scheduler(
        handler=HandlerRegistration(
            "record",
            frozenset({EventType.REPLAY_STARTED}),
            0,
            lambda _: HandlerResult("record"),
        )
    )
    event = make_event("duplicate-delivery", 5, ingest_sequence=1)
    assert scheduler.process_next(lambda _: None) is None
    scheduler.schedule(event)
    first = scheduler.process_next(lambda _: None)
    assert first is not None and first.dispatch.status is DispatchStatus.PREPARED
    scheduler.schedule(event)
    duplicate = scheduler.process_next(lambda _: None)
    assert duplicate is not None and duplicate.dispatch.status is DispatchStatus.DUPLICATE


def test_scheduler_rejects_derived_event_before_parent_and_cascade_overflow() -> None:
    from momentum_research_lab.engine.errors import (
        EventCascadeLimitError,
        InvalidDerivedEventError,
    )

    early_child = make_event(
        "early-child", 4, correlation_id=EventId("parent"), causation_id=EventId("parent")
    )
    scheduler = make_scheduler(
        handler=HandlerRegistration(
            "derive-early",
            frozenset({EventType.REPLAY_STARTED}),
            0,
            lambda _: HandlerResult("derive-early", derived_events=(early_child,)),
        )
    )
    scheduler.schedule(make_event("parent", 5, ingest_sequence=1))
    with pytest.raises(InvalidDerivedEventError):
        scheduler.process_next(lambda _: None)
    assert scheduler.queue.peek().event_id == EventId("parent")

    def derive(event: EventEnvelope) -> HandlerResult:
        child = make_event(
            f"child-{event.event_id}",
            event.barrier_ts_ns.value if event.barrier_ts_ns is not None else 0,
            ingest_sequence=0,
            correlation_id=event.correlation_id,
            causation_id=event.event_id,
        )
        return HandlerResult("derive", derived_events=(child,))

    cascade = make_scheduler(
        handler=HandlerRegistration("derive", frozenset({EventType.REPLAY_STARTED}), 0, derive),
        max_cascade_depth=1,
    )
    cascade.schedule(make_event("root", 5, ingest_sequence=1))
    cascade.process_next(lambda _: None)
    with pytest.raises(EventCascadeLimitError):
        cascade.process_next(lambda _: None)


def test_scheduler_barrier_resume_and_late_barrier_rejection() -> None:
    from momentum_research_lab.engine.errors import LateEventError

    scheduler = make_scheduler(
        handler=HandlerRegistration(
            "record",
            frozenset({EventType.REPLAY_STARTED}),
            0,
            lambda _: HandlerResult("record"),
        )
    )
    scheduler.schedule(make_event("barrier-event", 5, ingest_sequence=1))
    scheduler.process_barrier("open-barrier", TimestampNs(5), lambda _: None)
    assert scheduler.try_complete_barrier("open-barrier") is BarrierStatus.OPEN
    scheduler.mark_dataset_complete_through(TimestampNs(5))
    assert scheduler.try_complete_barrier("open-barrier") is BarrierStatus.COMPLETED
    with pytest.raises(LateEventError):
        scheduler.process_barrier("past-barrier", TimestampNs(4), lambda _: None)


def test_scheduler_timer_cancel_and_late_timer_anomaly() -> None:
    from momentum_research_lab.engine.errors import LateEventError

    scheduler = make_scheduler()
    timer = scheduler.schedule_timer("cancel-timer", TimestampNs(10))
    assert scheduler.cancel_timer("cancel-timer")
    assert not scheduler.cancel_timer("cancel-timer")
    scheduler.clock.advance_to(TimestampNs(20))
    with pytest.raises(LateEventError):
        scheduler.schedule_timer("late-timer", TimestampNs(19))
    assert scheduler.anomalies[-1].code.value == "LATE_EVENT"
    assert not scheduler.queue.contains(timer.event_id)


def test_scheduler_snapshot_rejects_timer_missing_from_queue() -> None:
    from dataclasses import replace

    from momentum_research_lab.engine.errors import SchedulerProcessingError

    scheduler = make_scheduler()
    scheduler.schedule_timer("snapshot-timer", TimestampNs(10))
    snapshot = scheduler.snapshot()
    broken_queue = replace(snapshot.queue, events=())
    broken_snapshot = replace(snapshot, queue=broken_queue)
    with pytest.raises(SchedulerProcessingError):
        EventScheduler.restore(broken_snapshot, scheduler.event_bus, scheduler.queue)


def test_scheduler_snapshot_rejects_invalid_idempotency_limits_and_depths() -> None:
    from dataclasses import replace

    scheduler = make_scheduler()
    snapshot = scheduler.snapshot()
    with pytest.raises(TypeError):
        replace(snapshot, idempotency=object())
    with pytest.raises(ValueError):
        replace(snapshot, next_ingest_sequence=-1)
    with pytest.raises(ValueError):
        replace(snapshot, next_ingest_sequence=True)
    with pytest.raises(ValueError):
        replace(snapshot, cascade_depths=((EventId("same"), 0), (EventId("same"), 1)))
    with pytest.raises(ValueError):
        replace(snapshot, cascade_depths=((EventId("bad"), -1),))
    with pytest.raises(ValueError):
        replace(snapshot, max_derived_events_per_dispatch=0)
    with pytest.raises(ValueError):
        replace(snapshot, max_cascade_depth=0)
    with pytest.raises(ValueError):
        replace(snapshot, max_receive_skew_ns=-1)
    with pytest.raises(TypeError):
        EventScheduler.restore(object(), scheduler.event_bus, scheduler.queue)  # type: ignore[arg-type]


def test_scheduler_schedule_requires_barrier_and_deduplicates_pending_event() -> None:
    from momentum_research_lab.engine.errors import SchedulerProcessingError

    scheduler = make_scheduler()
    missing_barrier = EventEnvelope(
        event_id=EventId("schedule-no-barrier"),
        event_type=EventType.REPLAY_STARTED,
        source_id=SOURCE,
        ingest_ts_ns=TimestampNs(1),
        schema_version=EVENT_ENVELOPE_SCHEMA_VERSION,
        payload=SystemPayload("replay"),
        producer_category="system",
    )
    with pytest.raises(SchedulerProcessingError):
        scheduler.schedule(missing_barrier)
    event = make_event("pending-duplicate", 5)
    assert scheduler.schedule(event)
    assert not scheduler.schedule(event)
    assert scheduler.submit_for_replay(make_event("replay-submit", 6))


def test_scheduler_rejects_corrupt_queued_late_and_missing_barrier_events() -> None:
    from momentum_research_lab.engine.errors import SchedulerProcessingError
    from momentum_research_lab.engine.scheduler.event_queue import QueueInsertStatus

    scheduler = make_scheduler()
    late = make_event("queued-late", 5, ingest_sequence=1)
    scheduler.schedule(late)
    scheduler.clock.advance_to(TimestampNs(6))
    with pytest.raises(LateEventError):
        scheduler.process_next(lambda _: None)
    assert scheduler.queue.contains(late.event_id)

    missing_barrier = EventEnvelope(
        event_id=EventId("corrupt-queued"),
        event_type=EventType.REPLAY_STARTED,
        source_id=SOURCE,
        ingest_ts_ns=TimestampNs(1),
        schema_version=EVENT_ENVELOPE_SCHEMA_VERSION,
        payload=SystemPayload("replay"),
        producer_category="system",
    )
    other = make_scheduler()
    other.queue.pop = lambda: missing_barrier  # type: ignore[method-assign]
    other.queue.put = lambda _: QueueInsertStatus.INSERTED  # type: ignore[method-assign]
    with pytest.raises(SchedulerProcessingError, match="queued event has no barrier"):
        other.process_next(lambda _: None)


def test_scheduler_abort_and_requeue_failure_paths_are_explicit() -> None:
    from momentum_research_lab.engine.errors import SchedulerProcessingError

    scheduler = make_scheduler(
        handler=HandlerRegistration(
            "record",
            frozenset({EventType.REPLAY_STARTED}),
            0,
            lambda _: HandlerResult("record"),
        )
    )
    event = make_event("abort-error", 5, ingest_sequence=1)
    scheduler.schedule(event)
    scheduler.event_bus.abort = lambda _: (_ for _ in ()).throw(RuntimeError("abort"))  # type: ignore[method-assign]
    with pytest.raises(RuntimeError, match="abort"):
        scheduler.process_next(lambda _: (_ for _ in ()).throw(RuntimeError("transaction")))
    assert scheduler.queue.contains(event.event_id)

    full = make_scheduler(
        max_pending=1,
        handler=HandlerRegistration(
            "record",
            frozenset({EventType.REPLAY_STARTED}),
            0,
            lambda _: HandlerResult("record"),
        ),
    )
    original = make_event("requeue-original", 10, ingest_sequence=1)
    filler = make_event("requeue-filler", 20, ingest_sequence=2)
    full.schedule(original)

    def fill_then_fail(_: object) -> None:
        full.queue.put(filler)
        raise RuntimeError("commit failed")

    with pytest.raises(SchedulerProcessingError, match="could not be returned"):
        full.process_next(fill_then_fail)  # type: ignore[arg-type]
    assert full.queue.contains(filler.event_id)


def test_scheduler_barrier_failure_mismatch_and_terminal_recheck() -> None:
    from momentum_research_lab.engine.errors import BarrierStateError

    scheduler = make_scheduler(
        handler=HandlerRegistration(
            "fail-handler",
            frozenset({EventType.REPLAY_STARTED}),
            0,
            lambda _: (_ for _ in ()).throw(RuntimeError("handler failure")),
        )
    )
    scheduler.barriers.create("existing", TimestampNs(10))
    with pytest.raises(BarrierStateError):
        scheduler.process_barrier("existing", TimestampNs(11), lambda _: None)
    scheduler.schedule(make_event("barrier-failure", 10, ingest_sequence=1))
    from momentum_research_lab.engine.errors import HandlerExecutionError

    with pytest.raises(HandlerExecutionError, match="handler raised"):
        scheduler.process_barrier("failed", TimestampNs(10), lambda _: None)
    assert scheduler.barriers.get("failed").status is BarrierStatus.FAILED

    completed = make_scheduler()
    completed.mark_dataset_complete_through(TimestampNs(10))
    completed.process_barrier("complete", TimestampNs(10), lambda _: None)
    assert completed.try_complete_barrier("complete") is BarrierStatus.COMPLETED


def test_scheduler_collects_sequence_and_clock_skew_anomalies() -> None:
    from momentum_research_lab.engine.scheduler.anomalies import ClockSkewMonitor

    scheduler = make_scheduler(
        handler=HandlerRegistration(
            "record",
            frozenset({EventType.REPLAY_STARTED}),
            0,
            lambda _: HandlerResult("record"),
        )
    )
    scheduler.clock_skew_monitor = ClockSkewMonitor(5)
    first = make_event("anomaly-seq-1", 10, sequence=1, ingest_sequence=1)
    second = EventEnvelope(
        event_id=EventId("anomaly-seq-3"),
        event_type=EventType.REPLAY_STARTED,
        source_id=SOURCE,
        ingest_ts_ns=TimestampNs(30),
        schema_version=EVENT_ENVELOPE_SCHEMA_VERSION,
        payload=SystemPayload("replay"),
        source_sequence=3,
        exchange_ts_ns=TimestampNs(10),
        recv_ts_ns=TimestampNs(20),
        available_at_ns=TimestampNs(20),
        barrier_ts_ns=TimestampNs(20),
        ingest_sequence=2,
        producer_category="system",
    )
    scheduler.schedule(first)
    scheduler.schedule(second)
    scheduler.process_next(lambda _: None)
    step = scheduler.process_next(lambda _: None)
    assert step is not None
    assert {item.code.value for item in step.anomalies} == {"GAP_DETECTED", "CLOCK_DRIFT"}
    assert len(scheduler.anomalies) == 2


def test_timer_snapshot_duplicate_active_state_and_restore_requeues_missing_event() -> None:
    from dataclasses import replace

    from momentum_research_lab.engine.scheduler.timers import (
        TimerManager,
        TimerSnapshot,
        TimerState,
    )

    state = TimerState(
        "duplicate",
        EventId("timer-one"),
        TimestampNs(10),
        None,
        0,
        0,
        0,
        1,
        EventId("timer-one"),
        None,
    )
    duplicate = replace(
        state,
        event_id=EventId("timer-two"),
        correlation_id=EventId("timer-two"),
    )
    with pytest.raises(ValueError):
        TimerSnapshot(1, (state, duplicate), ("duplicate",))
    snapshot = TimerSnapshot(1, (state,), ("duplicate",))
    queue = EventQueue(REGISTRY)
    restored = TimerManager.restore(snapshot, queue)
    assert queue.contains(state.event_id)
    assert restored.snapshot() == snapshot


def test_timer_manager_rejects_invalid_count_priority_and_firing_type() -> None:
    from momentum_research_lab.engine.errors import TimerError
    from momentum_research_lab.engine.scheduler.timers import TimerManager

    queue = EventQueue(REGISTRY)
    timers = TimerManager(queue)
    with pytest.raises(TimerError):
        timers.schedule(
            "negative-count",
            TimestampNs(1),
            ingest_sequence=1,
            recurrence_interval_ns=1,
            recurrence_count=-1,
        )
    with pytest.raises(TimerError):
        timers.schedule("boolean-priority", TimestampNs(1), ingest_sequence=1, source_priority=True)
    timer = timers.schedule("valid", TimestampNs(2), ingest_sequence=2)
    with pytest.raises(TimerError):
        timers.plan_next(make_event("not-a-timer", 2), next_ingest_sequence=3)
    assert timer.event_type is EventType.TIMER_FIRED


def test_watermark_effective_lookup_for_unseen_source_returns_none() -> None:
    tracker = WatermarkTracker((SOURCE,))
    assert tracker.effective_watermark(SOURCE) is None
    assert tracker.effective_watermark(SourceId("not-registered")) is None


def test_queue_batch_conflicts_are_checked_before_mutation() -> None:
    from dataclasses import replace

    from momentum_research_lab.engine.errors import (
        IdempotencyConflictError,
        OrderingConflictError,
    )

    queue = EventQueue(REGISTRY)
    first = make_event("batch-duplicate", 10, ingest_sequence=1)
    changed = replace(first, payload=SystemPayload("changed"))
    with pytest.raises(IdempotencyConflictError):
        queue.validate_batch((first, changed))
    left = make_event("batch-key-left", 20, ingest_sequence=2)
    right = make_event("batch-key-right", 20, ingest_sequence=2)
    with pytest.raises(OrderingConflictError):
        queue.validate_batch((left, right))
    assert len(queue) == 0


def test_scheduler_rejects_events_at_completed_watermark_but_allows_duplicates() -> None:
    from momentum_research_lab.engine.errors import LateEventError

    scheduler = make_scheduler(
        handler=HandlerRegistration(
            "record",
            frozenset({EventType.REPLAY_STARTED}),
            0,
            lambda _: HandlerResult("record"),
        )
    )
    event = make_event("watermark-duplicate", 10, ingest_sequence=1)
    scheduler.schedule(event)
    scheduler.process_next(lambda _: None)
    scheduler.mark_dataset_complete_through(TimestampNs(10))
    assert scheduler.schedule(event)
    duplicate = scheduler.process_next(lambda _: None)
    assert duplicate is not None and duplicate.dispatch.status is DispatchStatus.DUPLICATE
    with pytest.raises(LateEventError):
        scheduler.schedule(make_event("new-at-boundary", 10, ingest_sequence=2))
    with pytest.raises(LateEventError):
        scheduler.schedule_timer("late-timer-at-boundary", TimestampNs(10))
    assert scheduler.anomalies[-1].code.value == "LATE_EVENT"


def test_processed_ordering_keys_survive_pop_and_snapshot_restore() -> None:
    from momentum_research_lab.engine.errors import OrderingConflictError

    queue = EventQueue(REGISTRY)
    processed = make_event("processed-key", 10, ingest_sequence=1)
    queue.put(processed)
    popped = queue.pop()
    assert popped == processed
    queue.mark_processed(popped)
    restored = EventQueue.restore(queue.snapshot(), REGISTRY)
    conflict = make_event("different-id-same-key", 10, ingest_sequence=1)
    with pytest.raises(OrderingConflictError):
        restored.put(conflict)


def test_scheduler_rejects_same_complete_key_after_prior_event_commits() -> None:
    from momentum_research_lab.engine.errors import OrderingConflictError

    scheduler = make_scheduler(
        handler=HandlerRegistration(
            "record",
            frozenset({EventType.REPLAY_STARTED}),
            0,
            lambda _: HandlerResult("record"),
        )
    )
    first = make_event("processed-first", 10, ingest_sequence=1)
    scheduler.schedule(first)
    scheduler.process_next(lambda _: None)
    second = make_event("processed-second", 10, ingest_sequence=1)
    with pytest.raises(OrderingConflictError):
        scheduler.schedule(second)


def test_derived_event_identity_conflict_is_rejected_before_parent_commit() -> None:
    from momentum_research_lab.engine.errors import IdempotencyConflictError

    def derive(event: EventEnvelope) -> HandlerResult:
        if event.event_id == EventId("shared-child"):
            return HandlerResult("derive")
        payload = (
            SystemPayload("original")
            if event.event_id == EventId("parent-one")
            else SystemPayload("changed")
        )
        child = make_event(
            "shared-child",
            event.barrier_ts_ns.value if event.barrier_ts_ns is not None else 0,
            payload=payload,
            correlation_id=event.event_id,
            causation_id=event.event_id,
        )
        return HandlerResult("derive", derived_events=(child,))

    scheduler = make_scheduler(
        handler=HandlerRegistration(
            "derive", frozenset({EventType.REPLAY_STARTED}), 0, derive
        )
    )
    committed: list[EventId] = []
    scheduler.schedule(make_event("parent-one", 10, ingest_sequence=1))
    scheduler.process_next(lambda result: committed.append(result.event_id))
    scheduler.process_next(lambda result: committed.append(result.event_id))
    scheduler.schedule(make_event("parent-two", 20, ingest_sequence=3))
    with pytest.raises(IdempotencyConflictError):
        scheduler.process_next(lambda result: committed.append(result.event_id))
    assert committed == [EventId("parent-one"), EventId("shared-child")]
    assert scheduler.queue.contains(EventId("parent-two"))
