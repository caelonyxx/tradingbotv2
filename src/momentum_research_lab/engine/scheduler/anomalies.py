"""Structured scheduler anomalies for source order and comparable clock drift."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from momentum_research_lab.domain.events import EventEnvelope
from momentum_research_lab.domain.identifiers import EventId, SourceId
from momentum_research_lab.domain.primitives import TimestampNs


class SchedulerAnomalyCode(StrEnum):
    GAP_DETECTED = "GAP_DETECTED"
    NON_MONOTONIC_SEQUENCE = "NON_MONOTONIC_SEQUENCE"
    CROSSED_EVENT_ORDER = "CROSSED_EVENT_ORDER"
    LATE_EVENT = "LATE_EVENT"
    CLOCK_DRIFT = "CLOCK_DRIFT"


@dataclass(frozen=True, slots=True)
class SchedulerAnomaly:
    code: SchedulerAnomalyCode
    message: str
    event_id: EventId | None = None
    source_id: SourceId | None = None
    expected_sequence: int | None = None
    actual_sequence: int | None = None
    observed_at_ns: TimestampNs | None = None
    observed_delta_ns: int | None = None


@dataclass(frozen=True, slots=True)
class SequenceMonitorSnapshot:
    schema_version: int
    last_sequence_by_source: tuple[tuple[SourceId, int], ...]

    def __post_init__(self) -> None:
        if self.schema_version != 1:
            raise ValueError("unsupported sequence monitor snapshot schema version")
        source_ids = [item[0] for item in self.last_sequence_by_source]
        if len(source_ids) != len(set(source_ids)):
            raise ValueError("sequence monitor snapshot contains duplicate sources")
        if any(
            isinstance(sequence, bool) or not isinstance(sequence, int) or sequence < 0
            for _, sequence in self.last_sequence_by_source
        ):
            raise ValueError("sequence monitor values must be nonnegative integers")


class SequenceMonitor:
    """Track only authoritative source sequences; missing sequences stay missing."""

    def __init__(self, snapshot: SequenceMonitorSnapshot | None = None) -> None:
        self._last = (
            {} if snapshot is None else dict(snapshot.last_sequence_by_source)
        )

    def observe(self, event: EventEnvelope) -> SchedulerAnomaly | None:
        sequence = event.source_sequence
        if sequence is None:
            return None
        previous = self._last.get(event.source_id)
        self._last[event.source_id] = max(sequence, previous) if previous is not None else sequence
        if previous is None or sequence == previous + 1:
            return None
        if sequence > previous + 1:
            return SchedulerAnomaly(
                SchedulerAnomalyCode.GAP_DETECTED,
                "authoritative source sequence has a gap",
                event.event_id,
                event.source_id,
                previous + 1,
                sequence,
                event.barrier_ts_ns,
            )
        if sequence == previous:
            return SchedulerAnomaly(
                SchedulerAnomalyCode.NON_MONOTONIC_SEQUENCE,
                "authoritative source sequence was repeated",
                event.event_id,
                event.source_id,
                previous + 1,
                sequence,
                event.barrier_ts_ns,
            )
        return SchedulerAnomaly(
            SchedulerAnomalyCode.CROSSED_EVENT_ORDER,
            "event-time order crossed the authoritative source sequence",
            event.event_id,
            event.source_id,
            previous + 1,
            sequence,
            event.barrier_ts_ns,
        )

    def snapshot(self) -> SequenceMonitorSnapshot:
        return SequenceMonitorSnapshot(
            1,
            tuple(sorted(self._last.items(), key=lambda item: str(item[0]))),
        )

    @classmethod
    def restore(cls, snapshot: SequenceMonitorSnapshot) -> SequenceMonitor:
        return cls(snapshot)


class ClockSkewMonitor:
    """Compare receive and exchange timestamps only when both share a source clock contract."""

    def __init__(self, max_receive_skew_ns: int | None = None) -> None:
        if max_receive_skew_ns is not None and (
            isinstance(max_receive_skew_ns, bool)
            or not isinstance(max_receive_skew_ns, int)
            or max_receive_skew_ns < 0
        ):
            raise ValueError("max_receive_skew_ns must be a nonnegative integer")
        self.max_receive_skew_ns = max_receive_skew_ns

    def observe(self, event: EventEnvelope) -> SchedulerAnomaly | None:
        if (
            self.max_receive_skew_ns is None
            or event.recv_ts_ns is None
            or event.exchange_ts_ns is None
        ):
            return None
        skew = event.recv_ts_ns.value - event.exchange_ts_ns.value
        if skew <= self.max_receive_skew_ns:
            return None
        return SchedulerAnomaly(
            SchedulerAnomalyCode.CLOCK_DRIFT,
            "receive-versus-exchange timestamp skew exceeds configured tolerance",
            event.event_id,
            event.source_id,
            observed_at_ns=event.recv_ts_ns,
            observed_delta_ns=skew,
        )
