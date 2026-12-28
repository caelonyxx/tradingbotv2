"""Deterministic processing barriers over queue eligibility and source completeness."""

from __future__ import annotations

from dataclasses import dataclass, replace
from enum import StrEnum

from momentum_research_lab.domain.events import EventEnvelope
from momentum_research_lab.domain.primitives import TimestampNs
from momentum_research_lab.engine.errors import BarrierStateError
from momentum_research_lab.engine.scheduler.event_queue import EventQueue
from momentum_research_lab.engine.scheduler.watermark import WatermarkTracker


class BarrierStatus(StrEnum):
    OPEN = "OPEN"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"


@dataclass(frozen=True, slots=True)
class SimulationBarrier:
    barrier_id: str
    boundary: TimestampNs
    status: BarrierStatus = BarrierStatus.OPEN
    processed_event_count: int = 0
    failure_reason: str | None = None

    def __post_init__(self) -> None:
        if not self.barrier_id.strip():
            raise ValueError("barrier_id must be nonempty")
        if (
            isinstance(self.processed_event_count, bool)
            or not isinstance(self.processed_event_count, int)
            or self.processed_event_count < 0
        ):
            raise ValueError("processed_event_count must be nonnegative")
        if self.status is BarrierStatus.FAILED and not self.failure_reason:
            raise ValueError("failed barrier requires a failure reason")
        if self.status is not BarrierStatus.FAILED and self.failure_reason is not None:
            raise ValueError("only failed barriers may have a failure reason")


@dataclass(frozen=True, slots=True)
class BarrierCoordinatorSnapshot:
    schema_version: int
    barriers: tuple[SimulationBarrier, ...]

    def __post_init__(self) -> None:
        if self.schema_version != 1:
            raise ValueError("unsupported barrier snapshot schema version")
        ids = [item.barrier_id for item in self.barriers]
        if len(ids) != len(set(ids)):
            raise ValueError("barrier snapshot contains duplicate IDs")


class BarrierCoordinator:
    def __init__(self, snapshot: BarrierCoordinatorSnapshot | None = None) -> None:
        self._barriers = (
            {} if snapshot is None else {item.barrier_id: item for item in snapshot.barriers}
        )

    def create(self, barrier_id: str, boundary: TimestampNs) -> SimulationBarrier:
        if barrier_id in self._barriers:
            raise BarrierStateError(
                "barrier identity is already registered",
                context={"barrier_id": barrier_id},
            )
        barrier = SimulationBarrier(barrier_id, boundary)
        self._barriers[barrier_id] = barrier
        return barrier

    def get(self, barrier_id: str) -> SimulationBarrier:
        try:
            return self._barriers[barrier_id]
        except KeyError as exc:
            raise BarrierStateError(
                "barrier identity is not registered",
                context={"barrier_id": barrier_id},
            ) from exc

    def record_processed(self, barrier_id: str, event: EventEnvelope) -> SimulationBarrier:
        barrier = self.get(barrier_id)
        self._require_open(barrier)
        if event.barrier_ts_ns is None or event.barrier_ts_ns.value > barrier.boundary.value:
            raise BarrierStateError(
                "event is not eligible for this barrier",
                context={"barrier_id": barrier_id, "event_id": str(event.event_id)},
            )
        updated = replace(
            barrier, processed_event_count=barrier.processed_event_count + 1
        )
        self._barriers[barrier_id] = updated
        return updated

    def try_complete(
        self,
        barrier_id: str,
        queue: EventQueue,
        watermarks: WatermarkTracker,
    ) -> SimulationBarrier:
        barrier = self.get(barrier_id)
        self._require_open(barrier)
        next_event = queue.peek()
        if (
            next_event is not None
            and next_event.barrier_ts_ns is not None
            and next_event.barrier_ts_ns.value <= barrier.boundary.value
        ):
            return barrier
        if not watermarks.is_complete_through(barrier.boundary):
            return barrier
        completed = replace(barrier, status=BarrierStatus.COMPLETED)
        self._barriers[barrier_id] = completed
        return completed

    def fail(self, barrier_id: str, reason: str) -> SimulationBarrier:
        barrier = self.get(barrier_id)
        self._require_open(barrier)
        if not reason.strip():
            raise ValueError("barrier failure reason must be nonempty")
        failed = replace(barrier, status=BarrierStatus.FAILED, failure_reason=reason)
        self._barriers[barrier_id] = failed
        return failed

    def cancel(self, barrier_id: str) -> SimulationBarrier:
        barrier = self.get(barrier_id)
        self._require_open(barrier)
        cancelled = replace(barrier, status=BarrierStatus.CANCELLED)
        self._barriers[barrier_id] = cancelled
        return cancelled

    def snapshot(self) -> BarrierCoordinatorSnapshot:
        return BarrierCoordinatorSnapshot(
            1, tuple(sorted(self._barriers.values(), key=lambda item: item.barrier_id))
        )

    @staticmethod
    def _require_open(barrier: SimulationBarrier) -> None:
        if barrier.status is not BarrierStatus.OPEN:
            raise BarrierStateError(
                "barrier is not open",
                context={"barrier_id": barrier.barrier_id, "status": barrier.status.value},
            )

    @classmethod
    def restore(cls, snapshot: BarrierCoordinatorSnapshot) -> BarrierCoordinator:
        return cls(snapshot)
