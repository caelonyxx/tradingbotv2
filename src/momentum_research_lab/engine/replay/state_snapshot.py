"""Explicitly typed, versioned scheduler and application-state snapshots."""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

from momentum_research_lab.domain.enums import EventType
from momentum_research_lab.domain.identifiers import EventId, SourceId
from momentum_research_lab.domain.primitives import TimestampNs
from momentum_research_lab.engine.events.idempotency import IdempotencySnapshot
from momentum_research_lab.engine.events.payloads import TimerPayload
from momentum_research_lab.engine.events.registry import EventRegistry
from momentum_research_lab.engine.replay.journal_records import event_from_primitive
from momentum_research_lab.engine.scheduler.anomalies import (
    SchedulerAnomaly,
    SchedulerAnomalyCode,
    SequenceMonitorSnapshot,
)
from momentum_research_lab.engine.scheduler.barrier import (
    BarrierCoordinatorSnapshot,
    BarrierStatus,
    SimulationBarrier,
)
from momentum_research_lab.engine.scheduler.clock import SimulationClockSnapshot
from momentum_research_lab.engine.scheduler.event_queue import EventQueueSnapshot
from momentum_research_lab.engine.scheduler.ordering import EventOrderingKey
from momentum_research_lab.engine.scheduler.scheduler import SchedulerSnapshot
from momentum_research_lab.engine.scheduler.timers import TimerSnapshot, TimerState
from momentum_research_lab.engine.scheduler.watermark import WatermarkSnapshot
from momentum_research_lab.infrastructure.serialization import canonical_json_bytes


@dataclass(frozen=True, slots=True)
class StateSnapshot:
    schema_version: int
    scheduler: SchedulerSnapshot
    application_state: dict[str, Any]
    operator_states: dict[str, Any]

    def __post_init__(self) -> None:
        if isinstance(self.schema_version, bool) or self.schema_version != 1:
            raise ValueError("unsupported state snapshot schema version")
        if not isinstance(self.scheduler, SchedulerSnapshot):
            raise TypeError("state snapshot requires a SchedulerSnapshot")
        if not isinstance(self.application_state, dict) or not isinstance(
            self.operator_states, dict
        ):
            raise TypeError("application and operator state must be mappings")
        if any(not isinstance(key, str) or not key for key in self.application_state):
            raise ValueError("application state keys must be nonempty strings")
        if any(not isinstance(key, str) or not key for key in self.operator_states):
            raise ValueError("operator state keys must be nonempty strings")
        canonical_json_bytes(self.application_state)
        canonical_json_bytes(self.operator_states)

    def to_bytes(self) -> bytes:
        return canonical_json_bytes(self)

    @classmethod
    def from_bytes(cls, content: bytes, registry: EventRegistry) -> StateSnapshot:
        try:
            value = json.loads(content)
            if not isinstance(value, dict) or value.get("schema_version") != 1:
                raise ValueError("unsupported state snapshot schema version")
            return cls(
                schema_version=value["schema_version"],
                scheduler=scheduler_snapshot_from_primitive(value["scheduler"], registry),
                application_state=value["application_state"],
                operator_states=value["operator_states"],
            )
        except (KeyError, TypeError, ValueError, json.JSONDecodeError) as exc:
            raise ValueError("invalid or unsupported typed state snapshot") from exc


def scheduler_snapshot_from_primitive(
    value: dict[str, Any], registry: EventRegistry
) -> SchedulerSnapshot:
    """Decode every scheduler component through a fixed allow-list of domain types."""
    queue_raw = value["queue"]
    seen_keys = tuple(
        (EventOrderingKey(**key), EventId(event_id))
        for key, event_id in queue_raw["seen_keys"]
    )
    queue = EventQueueSnapshot(
        schema_version=queue_raw["schema_version"],
        events=tuple(event_from_primitive(item, registry) for item in queue_raw["events"]),
        seen_keys=seen_keys,
    )
    clock = SimulationClockSnapshot(**value["clock"])
    timer_raw = value["timers"]
    timers = TimerSnapshot(
        schema_version=timer_raw["schema_version"],
        states=tuple(
            TimerState(
                timer_id=item["timer_id"],
                event_id=EventId(item["event_id"]),
                scheduled_at_ns=TimestampNs(item["scheduled_at_ns"]),
                recurrence_interval_ns=item["recurrence_interval_ns"],
                recurrence_count=item["recurrence_count"],
                recurrence_index=item["recurrence_index"],
                source_priority=item["source_priority"],
                ingest_sequence=item["ingest_sequence"],
                correlation_id=EventId(item["correlation_id"]),
                causation_id=(
                    None if item["causation_id"] is None else EventId(item["causation_id"])
                ),
            )
            for item in timer_raw["states"]
        ),
        used_timer_ids=tuple(timer_raw["used_timer_ids"]),
    )
    barrier_raw = value["barriers"]
    barriers = BarrierCoordinatorSnapshot(
        schema_version=barrier_raw["schema_version"],
        barriers=tuple(
            SimulationBarrier(
                barrier_id=item["barrier_id"],
                boundary=TimestampNs(item["boundary"]),
                status=BarrierStatus(item["status"]),
                processed_event_count=item["processed_event_count"],
                failure_reason=item["failure_reason"],
            )
            for item in barrier_raw["barriers"]
        ),
    )
    watermark_raw = value["watermarks"]
    watermarks = WatermarkSnapshot(
        schema_version=watermark_raw["schema_version"],
        expected_sources=tuple(SourceId(item) for item in watermark_raw["expected_sources"]),
        source_watermarks=tuple(
            (SourceId(item[0]), TimestampNs(item[1]))
            for item in watermark_raw["source_watermarks"]
        ),
        allowed_lateness_ns=watermark_raw["allowed_lateness_ns"],
        dataset_complete_through_ns=(
            None
            if watermark_raw["dataset_complete_through_ns"] is None
            else TimestampNs(watermark_raw["dataset_complete_through_ns"])
        ),
    )
    sequence_raw = value["sequences"]
    sequences = SequenceMonitorSnapshot(
        schema_version=sequence_raw["schema_version"],
        last_sequence_by_source=tuple(
            (SourceId(item[0]), item[1]) for item in sequence_raw["last_sequence_by_source"]
        ),
    )
    idempotency_raw = value["idempotency"]
    idempotency = IdempotencySnapshot(
        schema_version=idempotency_raw["schema_version"],
        entries=tuple(tuple(item) for item in idempotency_raw["entries"]),
    )
    anomalies = tuple(
        SchedulerAnomaly(
            code=SchedulerAnomalyCode(item["code"]),
            message=item["message"],
            event_id=None if item["event_id"] is None else EventId(item["event_id"]),
            source_id=None if item["source_id"] is None else SourceId(item["source_id"]),
            expected_sequence=item["expected_sequence"],
            actual_sequence=item["actual_sequence"],
            observed_at_ns=(
                None
                if item["observed_at_ns"] is None
                else TimestampNs(item["observed_at_ns"])
            ),
            observed_delta_ns=item["observed_delta_ns"],
        )
        for item in value["anomalies"]
    )
    queued_timer_events = {
        str(event.event_id): event
        for event in queue.events
        if event.event_type is EventType.TIMER_FIRED
        and isinstance(event.payload, TimerPayload)
    }
    active_timer_events = {
        str(state.event_id): state
        for state in timers.states
    }
    if (
        len(active_timer_events) != len(timers.states)
        or len(queued_timer_events) != len(timers.states)
        or set(queued_timer_events) != set(active_timer_events)
    ):
        raise ValueError("timer snapshot state and pending timer queue are inconsistent")
    for event_id, event in queued_timer_events.items():
        state = active_timer_events[event_id]
        payload = event.payload
        if (
            not isinstance(payload, TimerPayload)
            or state.timer_id != payload.timer_id
            or state.scheduled_at_ns != payload.scheduled_at_ns
            or state.recurrence_index != payload.recurrence_index
            or state.ingest_sequence != event.ingest_sequence
            or state.source_priority != event.source_priority
        ):
            raise ValueError("pending timer event does not match restored timer state")
    if len({state.timer_id for state in timers.states}) != len(timers.states):
        raise ValueError("timer snapshot contains duplicate active timer identities")
    if len(set(timers.used_timer_ids)) != len(timers.used_timer_ids):
        raise ValueError("timer snapshot history contains duplicate timer identities")
    if not {state.timer_id for state in timers.states}.issubset(set(timers.used_timer_ids)):
        raise ValueError("active timer identities are missing from timer history")
    return SchedulerSnapshot(
        schema_version=value["schema_version"],
        queue=queue,
        clock=clock,
        timers=timers,
        barriers=barriers,
        watermarks=watermarks,
        sequences=sequences,
        idempotency=idempotency,
        next_ingest_sequence=value["next_ingest_sequence"],
        cascade_depths=tuple(
            (EventId(item[0]), item[1]) for item in value["cascade_depths"]
        ),
        anomalies=anomalies,
        max_derived_events_per_dispatch=value["max_derived_events_per_dispatch"],
        max_cascade_depth=value["max_cascade_depth"],
        max_receive_skew_ns=value["max_receive_skew_ns"],
    )
