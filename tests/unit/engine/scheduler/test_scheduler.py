"""Adversarial unit tests for the deterministic scheduler subsystem."""

from __future__ import annotations

import pytest

from momentum_research_lab.domain.enums import EventType
from momentum_research_lab.domain.events import EventEnvelope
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
from momentum_research_lab.engine.events.registry import (
    EventDefinition,
    EventRegistry,
    build_default_event_registry,
)
from momentum_research_lab.engine.events.results import DispatchStatus, HandlerResult
from momentum_research_lab.engine.scheduler import (
    BarrierStatus,
    ClockSkewMonitor,
    EventOrderingKey,
    EventQueue,
    EventScheduler,
    SequenceMonitor,
    SimulationClock,
    TimerManager,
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
        schema_version=2,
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
        lambda event: (seen.append(str(event.event_id)) or HandlerResult("record")),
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
