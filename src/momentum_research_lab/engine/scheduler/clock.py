"""Logical simulation clock with monotonic advancement and typed snapshots."""

from __future__ import annotations

from dataclasses import dataclass

from momentum_research_lab.domain.events import EventEnvelope
from momentum_research_lab.domain.identifiers import EventId
from momentum_research_lab.domain.primitives import TimestampNs
from momentum_research_lab.engine.errors import ClockRegressionError, InvalidSchedulerEventError


@dataclass(frozen=True, slots=True)
class SimulationClockSnapshot:
    schema_version: int
    current_time_ns: int | None
    last_event_id: str | None
    processed_event_count: int

    def __post_init__(self) -> None:
        if self.schema_version != 1:
            raise ValueError("unsupported simulation clock snapshot schema version")
        if self.current_time_ns is not None and (
            isinstance(self.current_time_ns, bool)
            or not isinstance(self.current_time_ns, int)
            or self.current_time_ns < 0
        ):
            raise ValueError("clock snapshot timestamp must be a nonnegative integer")
        if (
            isinstance(self.processed_event_count, bool)
            or not isinstance(self.processed_event_count, int)
            or self.processed_event_count < 0
        ):
            raise ValueError("processed_event_count must be a nonnegative integer")


class SimulationClock:
    """No wall-clock reads: all time advances are explicit simulation inputs."""

    def __init__(self, snapshot: SimulationClockSnapshot | None = None) -> None:
        self._current_time_ns = (
            None
            if snapshot is None
            else (
                None
                if snapshot.current_time_ns is None
                else TimestampNs(snapshot.current_time_ns)
            )
        )
        self._last_event_id = (
            None
            if snapshot is None or snapshot.last_event_id is None
            else EventId(snapshot.last_event_id)
        )
        self._processed_event_count = 0 if snapshot is None else snapshot.processed_event_count

    @property
    def current_time_ns(self) -> TimestampNs | None:
        return self._current_time_ns

    @property
    def last_event_id(self) -> EventId | None:
        return self._last_event_id

    @property
    def processed_event_count(self) -> int:
        return self._processed_event_count

    def advance_to(self, timestamp: TimestampNs) -> None:
        if self._current_time_ns is not None and timestamp.value < self._current_time_ns.value:
            raise ClockRegressionError(
                "simulation clock cannot move backwards",
                context={
                    "current_time_ns": self._current_time_ns.value,
                    "requested_time_ns": timestamp.value,
                },
            )
        self._current_time_ns = timestamp

    def advance_event(self, event: EventEnvelope) -> None:
        if event.barrier_ts_ns is None:
            raise InvalidSchedulerEventError(
                "event cannot advance the simulation clock without a barrier timestamp",
                context={"event_id": str(event.event_id)},
            )
        self.advance_to(event.barrier_ts_ns)
        self._last_event_id = event.event_id
        self._processed_event_count += 1

    def snapshot(self) -> SimulationClockSnapshot:
        return SimulationClockSnapshot(
            schema_version=1,
            current_time_ns=(
                None if self._current_time_ns is None else self._current_time_ns.value
            ),
            last_event_id=(None if self._last_event_id is None else str(self._last_event_id)),
            processed_event_count=self._processed_event_count,
        )

    @classmethod
    def restore(cls, snapshot: SimulationClockSnapshot) -> SimulationClock:
        return cls(snapshot)
