from __future__ import annotations

from dataclasses import replace

import pytest

from momentum_research_lab.domain.enums import EventType
from momentum_research_lab.domain.events import EVENT_ENVELOPE_SCHEMA_VERSION, EventEnvelope
from momentum_research_lab.domain.identifiers import (
    DatasetId,
    DatasetRevisionId,
    EventId,
    InstrumentId,
    SourceId,
)
from momentum_research_lab.domain.primitives import TimestampNs
from momentum_research_lab.engine.errors import (
    BarrierStateError,
    ClockRegressionError,
    EventCascadeLimitError,
    IdempotencyConflictError,
    InvalidDerivedEventError,
    LateEventError,
    OrderingConflictError,
    QueueCapacityExceededError,
    TimerError,
    WatermarkError,
)
from momentum_research_lab.engine.events.dispatcher import EventBus
from momentum_research_lab.engine.events.handlers import HandlerRegistration
from momentum_research_lab.engine.events.payloads import (
    MarketDataReferencePayload,
    SystemPayload,
)
from momentum_research_lab.engine.events.registry import build_default_event_registry
from momentum_research_lab.engine.events.results import HandlerResult
from momentum_research_lab.engine.scheduler import (
    BarrierCoordinator,
    BarrierStatus,
    ClockSkewMonitor,
    EventOrderingKey,
    EventQueue,
    EventQueueSnapshot,
    EventScheduler,
    QueueInsertStatus,
    SchedulerAnomalyCode,
    SequenceMonitor,
    SimulationClock,
    TimerManager,
    WatermarkTracker,
)

SOURCE = SourceId("test-market-source")
OTHER_SOURCE = SourceId("test-market-source-b")
INSTRUMENT = InstrumentId("BINANCE:ETHUSDT")


def market_event(
    event_id: str,
    barrier_ns: int,
    *,
    source_id: SourceId = SOURCE,
    source_sequence: int | None = None,
    source_priority: int = 0,
    source_record_ordinal: int | None = None,
    ingest_sequence: int | None = 1,
) -> EventEnvelope:
    barrier = TimestampNs(barrier_ns)
    payload = MarketDataReferencePayload(
        DatasetId("scheduler-test-dataset"),
        DatasetRevisionId("scheduler-test-revision"),
        INSTRUMENT,
        source_id,
        f"record-{event_id}",
        f"revision-{event_id}",
        EventType.BAR_CLOSE.value,
        TimestampNs(barrier_ns - 10),
        barrier,
    )
    return EventEnvelope(
        event_id=EventId(event_id),
        event_type=EventType.BAR_CLOSE,
        source_id=source_id,
        ingest_ts_ns=TimestampNs(barrier_ns + 20),
        schema_version=EVENT_ENVELOPE_SCHEMA_VERSION,
        payload=payload,
        source_sequence=source_sequence,
        exchange_ts_ns=TimestampNs(barrier_ns - 20),
        recv_ts_ns=TimestampNs(barrier_ns - 10),
        source_priority=source_priority,
        source_record_ordinal=source_record_ordinal,
        ingest_sequence=ingest_sequence,
        available_at_ns=barrier,
        barrier_ts_ns=barrier,
        producer_category="market-data",
    )


def system_event(
    event_id: str,
    barrier_ns: int,
    *,
    causation_id: EventId,
    correlation_id: EventId,
) -> EventEnvelope:
    timestamp = TimestampNs(barrier_ns)
    return EventEnvelope(
        event_id=EventId(event_id),
        event_type=EventType.REPLAY_STARTED,
        source_id=SourceId("scheduler-system"),
        ingest_ts_ns=timestamp,
        schema_version=EVENT_ENVELOPE_SCHEMA_VERSION,
        payload=SystemPayload("replay-start"),
        ingest_sequence=None,
        available_at_ns=timestamp,
        barrier_ts_ns=timestamp,
        correlation_id=correlation_id,
        causation_id=causation_id,
        producer_category="system",
    )


def make_bus(registry=None, *, handler=None, include_timer=False) -> EventBus:
    selected_registry = registry or build_default_event_registry()
    bus = EventBus(selected_registry)
    callback = handler or (lambda _: HandlerResult("market-handler"))
    bus.register_handler(
        HandlerRegistration(
            "market-handler", frozenset({EventType.BAR_CLOSE}), 0, callback
        )
    )
    if include_timer:
        bus.register_handler(
            HandlerRegistration(
                "timer-handler",
                frozenset({EventType.TIMER_FIRED}),
                0,
                lambda _: HandlerResult("timer-handler"),
            )
        )
    return bus


def make_queue(registry=None, *, max_pending=None) -> EventQueue:
    return EventQueue(registry or build_default_event_registry(), max_pending=max_pending)


def test_ordering_key_is_canonical_and_insertion_independent() -> None:
    registry = build_default_event_registry()
    first = market_event("first", 100, source_sequence=9, source_priority=0, ingest_sequence=9)
    second = market_event("second", 100, source_sequence=2, source_priority=0, ingest_sequence=2)
    third = market_event("third", 100, source_sequence=1, source_priority=1, ingest_sequence=1)
    later = market_event("later", 200, source_sequence=1, ingest_sequence=10)
    missing = market_event("missing", 100, source_sequence=None, ingest_sequence=11)
    queue_a = EventQueue(registry)
    queue_b = EventQueue(registry)
    for item in (first, second, third, later, missing):
        queue_a.put(item)
    for item in (missing, later, third, second, first):
        queue_b.put(item)
    expected = ("second", "first", "missing", "third", "later")
    assert tuple(str(item.event_id) for item in queue_a.pending_events) == expected
    assert tuple(str(item.event_id) for item in queue_b.pending_events) == expected
    assert EventOrderingKey.from_event(first).as_tuple()[0] == 100


def test_queue_deduplicates_conflicts_bounds_and_restores_order() -> None:
    queue = make_queue(max_pending=2)
    first = market_event("queue-1", 100, source_sequence=1, ingest_sequence=1)
    second = market_event("queue-2", 200, source_sequence=2, ingest_sequence=2)
    assert queue.put(first) is QueueInsertStatus.INSERTED
    assert queue.put(first) is QueueInsertStatus.DUPLICATE
    with pytest.raises(IdempotencyConflictError):
        queue.put(replace(first, source_priority=1))
    queue.put(second)
    with pytest.raises(QueueCapacityExceededError):
        queue.put(market_event("queue-3", 300, source_sequence=3, ingest_sequence=3))
    snapshot = queue.snapshot()
    restored = EventQueue.restore(snapshot, queue.registry, max_pending=2)
    assert restored.pending_events == queue.pending_events
    assert restored.pop_eligible(TimestampNs(150)) == first
    assert restored.remove(second.event_id)
    assert len(restored) == 0


def test_queue_rejects_ambiguous_ordering_keys_and_bad_snapshots() -> None:
    queue = make_queue()
    queue.put(
        market_event("ordering-left", 100, source_sequence=1, source_record_ordinal=4, ingest_sequence=5)
    )
    with pytest.raises(OrderingConflictError):
        queue.put(
            market_event("ordering-right", 100, source_sequence=1, source_record_ordinal=4, ingest_sequence=5)
        )
    with pytest.raises(ValueError, match="duplicate event IDs"):
        EventQueueSnapshot(1, (market_event("same", 100), market_event("same", 100)))


def test_simulation_clock_is_monotonic_and_snapshotable() -> None:
    clock = SimulationClock()
    event = market_event("clock-event", 100)
    clock.advance_event(event)
    clock.advance_to(TimestampNs(150))
    restored = SimulationClock.restore(clock.snapshot())
    assert restored.current_time_ns == TimestampNs(150)
    assert restored.last_event_id == event.event_id
    assert restored.processed_event_count == 1
    with pytest.raises(ClockRegressionError):
        restored.advance_to(TimestampNs(149))


def test_watermarks_require_all_sources_or_explicit_dataset_boundary() -> None:
    tracker = WatermarkTracker((SOURCE, OTHER_SOURCE), allowed_lateness_ns=10)
    assert tracker.advance(SOURCE, TimestampNs(100)) == TimestampNs(90)
    assert not tracker.is_complete_through(TimestampNs(90))
    assert tracker.advance(OTHER_SOURCE, TimestampNs(110)) == TimestampNs(100)
    assert tracker.is_complete_through(TimestampNs(90))
    with pytest.raises(WatermarkError):
        tracker.advance(SOURCE, TimestampNs(90))
    restored = WatermarkTracker.restore(tracker.snapshot())
    assert restored.is_complete_through(TimestampNs(90))
    with pytest.raises(WatermarkError):
        tracker.advance(SourceId("unexpected"), TimestampNs(200))


def test_empty_source_set_requires_materialized_dataset_boundary() -> None:
    tracker = WatermarkTracker()
    assert not tracker.is_complete_through(TimestampNs(100))
    tracker.mark_dataset_complete_through(TimestampNs(100))
    assert tracker.is_complete_through(TimestampNs(100))
    with pytest.raises(WatermarkError):
        tracker.mark_dataset_complete_through(TimestampNs(99))


def test_barrier_waits_for_eligible_events_and_watermark_completeness() -> None:
    queue = make_queue()
    event = market_event("barrier-event", 100)
    queue.put(event)
    watermarks = WatermarkTracker((SOURCE,))
    coordinator = BarrierCoordinator()
    coordinator.create("barrier-1", TimestampNs(100))
    assert coordinator.try_complete("barrier-1", queue, watermarks).status is BarrierStatus.OPEN
    queue.pop()
    assert coordinator.try_complete("barrier-1", queue, watermarks).status is BarrierStatus.OPEN
    watermarks.advance(SOURCE, TimestampNs(100))
    coordinator.record_processed("barrier-1", event)
    complete = coordinator.try_complete("barrier-1", queue, watermarks)
    assert complete.status is BarrierStatus.COMPLETED
    assert complete.processed_event_count == 1
    with pytest.raises(BarrierStateError):
        coordinator.cancel("barrier-1")


def test_sequence_and_clock_monitors_emit_structured_anomalies() -> None:
    monitor = SequenceMonitor()
    assert monitor.observe(market_event("seq-1", 100, source_sequence=1)) is None
    gap = monitor.observe(market_event("seq-3", 110, source_sequence=3))
    assert gap is not None and gap.code is SchedulerAnomalyCode.GAP_DETECTED
    repeated = monitor.observe(market_event("seq-3-repeat", 120, source_sequence=3))
    assert repeated is not None
    assert repeated.code is SchedulerAnomalyCode.NON_MONOTONIC_SEQUENCE
    crossed = monitor.observe(market_event("seq-2", 130, source_sequence=2))
    assert crossed is not None and crossed.code is SchedulerAnomalyCode.CROSSED_EVENT_ORDER
    assert monitor.observe(market_event("seq-unknown", 140)) is None

    clock_monitor = ClockSkewMonitor(max_receive_skew_ns=5)
    skewed = replace(
        market_event("skewed", 100),
        recv_ts_ns=TimestampNs(90),
        exchange_ts_ns=TimestampNs(70),
    )
    anomaly = clock_monitor.observe(skewed)
    assert anomaly is not None and anomaly.code is SchedulerAnomalyCode.CLOCK_DRIFT
    assert anomaly.observed_delta_ns == 20


def test_timer_manager_supports_recurrence_cancellation_and_restore() -> None:
    registry = build_default_event_registry()
    queue = EventQueue(registry)
    timers = TimerManager(queue)
    first = timers.schedule(
        "heartbeat",
        TimestampNs(100),
        ingest_sequence=1,
        recurrence_interval_ns=10,
        recurrence_count=1,
    )
    assert first.event_type is EventType.TIMER_FIRED
    queue.pop()
    second = timers.on_fired(first, next_ingest_sequence=2)
    assert second is not None
    assert second.barrier_ts_ns == TimestampNs(110)
    assert second.causation_id == first.event_id
    assert second.correlation_id == first.correlation_id
    queue.pop()
    assert timers.on_fired(second, next_ingest_sequence=3) is None
    assert timers.snapshot().states == ()
    with pytest.raises(TimerError):
        timers.schedule("heartbeat", TimestampNs(200), ingest_sequence=3)

    pending = timers.schedule("cancel-me", TimestampNs(300), ingest_sequence=4)
    assert timers.cancel("cancel-me")
    assert not queue.contains(pending.event_id)
    assert not timers.cancel("cancel-me")

    active = timers.schedule("restore-me", TimestampNs(400), ingest_sequence=5)
    queue_snapshot = queue.snapshot()
    timer_snapshot = timers.snapshot()
    restored_queue = EventQueue.restore(queue_snapshot, registry)
    restored_timers = TimerManager.restore(timer_snapshot, restored_queue)
    assert restored_queue.contains(active.event_id)
    assert restored_timers.snapshot() == timer_snapshot


def test_scheduler_orders_events_and_keeps_future_events_out_of_barrier() -> None:
    registry = build_default_event_registry()
    seen: list[str] = []
    bus = make_bus(
        registry,
        handler=lambda event: (
            seen.append(str(event.event_id)) or HandlerResult("market-handler")
        ),
    )
    queue = EventQueue(registry)
    watermarks = WatermarkTracker()
    scheduler = EventScheduler(bus, queue, watermarks=watermarks)
    scheduler.schedule(market_event("future", 200, ingest_sequence=20))
    scheduler.schedule(market_event("earlier", 100, ingest_sequence=10))
    scheduler.mark_dataset_complete_through(TimestampNs(150))
    steps = scheduler.process_barrier(
        "through-150", TimestampNs(150), lambda _: None
    )
    assert [str(step.event.event_id) for step in steps] == ["earlier"]
    assert seen == ["earlier"]
    assert scheduler.clock.current_time_ns == TimestampNs(150)
    assert queue.peek() is not None and queue.peek().event_id == EventId("future")
    with pytest.raises(LateEventError):
        scheduler.schedule(market_event("late", 149, ingest_sequence=30))
    assert scheduler.anomalies[-1].code is SchedulerAnomalyCode.LATE_EVENT


def test_scheduler_retries_failed_state_commit_without_acknowledging_event() -> None:
    registry = build_default_event_registry()
    bus = make_bus(registry)
    queue = EventQueue(registry)
    scheduler = EventScheduler(bus, queue)
    event = market_event("retry-event", 100, ingest_sequence=1)
    scheduler.schedule(event)

    def fail(_: object) -> None:
        raise RuntimeError("state transaction failed")

    with pytest.raises(RuntimeError, match="state transaction"):
        scheduler.process_next(fail)  # type: ignore[arg-type]
    assert queue.peek() == event
    assert len(bus.ledger) == 0
    step = scheduler.process_next(lambda _: None)
    assert step is not None and step.event.event_id == event.event_id
    assert len(bus.ledger) == 1
    assert scheduler.clock.processed_event_count == 1


def test_scheduler_validates_causal_barrier_and_assigns_derived_ordinals() -> None:
    parent = market_event("parent-event", 100, ingest_sequence=1)
    child = system_event(
        "child-event",
        110,
        causation_id=parent.event_id,
        correlation_id=parent.event_id,
    )
    registry = build_default_event_registry()
    bus = make_bus(
        registry,
        handler=lambda _: HandlerResult("market-handler", derived_events=(child,)),
    )
    queue = EventQueue(registry)
    scheduler = EventScheduler(bus, queue)
    scheduler.schedule(parent)
    step = scheduler.process_next(lambda _: None)
    assert step is not None and step.derived_events_enqueued == 1
    queued_child = queue.peek()
    assert queued_child is not None
    assert queued_child.derived_event_ordinal == 1
    assert queued_child.ingest_sequence == 2

    bad_parent = market_event("bad-parent", 200, ingest_sequence=3)
    bad_child = system_event(
        "bad-child",
        190,
        causation_id=bad_parent.event_id,
        correlation_id=bad_parent.event_id,
    )
    bad_bus = make_bus(
        registry,
        handler=lambda _: HandlerResult("market-handler", derived_events=(bad_child,)),
    )
    bad_queue = EventQueue(registry)
    bad_scheduler = EventScheduler(bad_bus, bad_queue)
    bad_scheduler.schedule(bad_parent)
    with pytest.raises(InvalidDerivedEventError):
        bad_scheduler.process_next(lambda _: None)
    assert bad_queue.peek() == bad_parent
    assert len(bad_bus.ledger) == 0


def test_scheduler_timer_recurrence_uses_the_same_queue_and_barrier() -> None:
    registry = build_default_event_registry()
    bus = make_bus(registry, include_timer=True)
    queue = EventQueue(registry)
    scheduler = EventScheduler(bus, queue)
    scheduler.schedule_timer(
        "recurring",
        TimestampNs(100),
        recurrence_interval_ns=10,
        recurrence_count=1,
    )
    scheduler.mark_dataset_complete_through(TimestampNs(110))
    steps = scheduler.process_barrier(
        "timer-barrier", TimestampNs(110), lambda _: None
    )
    assert len(steps) == 2
    assert all(step.event.event_type is EventType.TIMER_FIRED for step in steps)
    assert len(queue) == 0
    assert scheduler.clock.current_time_ns == TimestampNs(110)
    assert scheduler.timers.snapshot().states == ()


def test_scheduler_snapshot_restores_queue_clock_timers_and_watermarks() -> None:
    registry = build_default_event_registry()
    bus = make_bus(registry, include_timer=True)
    queue = EventQueue(registry, max_pending=10)
    scheduler = EventScheduler(bus, queue, max_derived_events_per_dispatch=20)
    scheduler.schedule(market_event("pending-event", 200, ingest_sequence=5))
    scheduler.schedule_timer("pending-timer", TimestampNs(250))
    scheduler.mark_dataset_complete_through(TimestampNs(150))
    snapshot = scheduler.snapshot()

    restored_bus = make_bus(registry, include_timer=True)
    restored = EventScheduler.restore(snapshot, restored_bus, queue)
    assert restored.queue.pending_events == scheduler.queue.pending_events
    assert restored.clock.snapshot() == scheduler.clock.snapshot()
    assert restored.timers.snapshot() == scheduler.timers.snapshot()
    assert restored.watermarks.snapshot() == scheduler.watermarks.snapshot()
    assert restored._next_ingest_sequence == scheduler._next_ingest_sequence
    assert restored.max_derived_events_per_dispatch == 20


def test_scheduler_enforces_per_dispatch_derived_event_limit() -> None:
    parent = market_event("cascade-parent", 100, ingest_sequence=1)
    first = system_event(
        "cascade-child-1", 110, causation_id=parent.event_id, correlation_id=parent.event_id
    )
    second = system_event(
        "cascade-child-2", 120, causation_id=parent.event_id, correlation_id=parent.event_id
    )
    registry = build_default_event_registry()
    bus = make_bus(
        registry,
        handler=lambda _: HandlerResult(
            "market-handler", derived_events=(first, second)
        ),
    )
    queue = EventQueue(registry)
    scheduler = EventScheduler(bus, queue, max_derived_events_per_dispatch=1)
    scheduler.schedule(parent)
    with pytest.raises(EventCascadeLimitError):
        scheduler.process_next(lambda _: None)
    assert queue.peek() == parent
    assert len(bus.ledger) == 0
