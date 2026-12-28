"""Explicit source watermarks and materialized-dataset completeness boundaries."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass

from momentum_research_lab.domain.identifiers import SourceId
from momentum_research_lab.domain.primitives import TimestampNs
from momentum_research_lab.engine.errors import WatermarkError


@dataclass(frozen=True, slots=True)
class WatermarkSnapshot:
    schema_version: int
    expected_sources: tuple[SourceId, ...]
    source_watermarks: tuple[tuple[SourceId, TimestampNs], ...]
    allowed_lateness_ns: int
    dataset_complete_through_ns: TimestampNs | None

    def __post_init__(self) -> None:
        if self.schema_version != 1:
            raise ValueError("unsupported watermark snapshot schema version")
        if (
            isinstance(self.allowed_lateness_ns, bool)
            or not isinstance(self.allowed_lateness_ns, int)
            or self.allowed_lateness_ns < 0
        ):
            raise ValueError("allowed_lateness_ns must be a nonnegative integer")
        if len(self.expected_sources) != len(set(self.expected_sources)):
            raise ValueError("watermark expected sources must be unique")
        watermark_sources = [item[0] for item in self.source_watermarks]
        if len(watermark_sources) != len(set(watermark_sources)):
            raise ValueError("watermark snapshot contains duplicate source watermarks")
        if not set(watermark_sources).issubset(set(self.expected_sources)):
            raise ValueError("watermark snapshot contains an unexpected source")


class WatermarkTracker:
    """Watermarks are source-derived or explicit dataset boundaries, never wall-clock guesses."""

    def __init__(
        self,
        expected_sources: Iterable[SourceId] = (),
        *,
        allowed_lateness_ns: int = 0,
        snapshot: WatermarkSnapshot | None = None,
    ) -> None:
        self._watermarks: dict[SourceId, TimestampNs] = {}
        self._dataset_complete_through_ns: TimestampNs | None = None
        if snapshot is not None:
            self.expected_sources = snapshot.expected_sources
            self.allowed_lateness_ns = snapshot.allowed_lateness_ns
            self._watermarks.update(snapshot.source_watermarks)
            if snapshot.dataset_complete_through_ns is not None:
                self.mark_dataset_complete_through(snapshot.dataset_complete_through_ns)
            return
        sources = tuple(expected_sources)
        if len(sources) != len(set(sources)):
            raise ValueError("expected watermark sources must be unique")
        if (
            isinstance(allowed_lateness_ns, bool)
            or not isinstance(allowed_lateness_ns, int)
            or allowed_lateness_ns < 0
        ):
            raise ValueError("allowed_lateness_ns must be a nonnegative integer")
        self.expected_sources = sources
        self.allowed_lateness_ns = allowed_lateness_ns

    def advance(self, source_id: SourceId, observed_event_time: TimestampNs) -> TimestampNs:
        if source_id not in self.expected_sources:
            raise WatermarkError(
                "watermark update came from an unregistered source",
                context={"source_id": str(source_id)},
            )
        effective_value = max(0, observed_event_time.value - self.allowed_lateness_ns)
        candidate = TimestampNs(effective_value)
        previous = self._watermarks.get(source_id)
        if previous is not None and candidate.value < previous.value:
            raise WatermarkError(
                "source watermark cannot move backwards",
                context={
                    "source_id": str(source_id),
                    "previous_watermark_ns": previous.value,
                    "candidate_watermark_ns": candidate.value,
                },
            )
        self._watermarks[source_id] = candidate
        return candidate

    def mark_dataset_complete_through(self, boundary: TimestampNs) -> None:
        current = self._dataset_complete_through_ns
        if current is not None and boundary.value < current.value:
            raise WatermarkError(
                "materialized dataset completeness boundary cannot move backwards",
                context={
                    "previous_boundary_ns": current.value,
                    "candidate_boundary_ns": boundary.value,
                },
            )
        self._dataset_complete_through_ns = boundary

    def effective_watermark(self, source_id: SourceId) -> TimestampNs | None:
        return self._watermarks.get(source_id)

    def is_complete_through(self, boundary: TimestampNs) -> bool:
        if (
            self._dataset_complete_through_ns is not None
            and self._dataset_complete_through_ns.value >= boundary.value
        ):
            return True
        if not self.expected_sources:
            return False
        return all(
            self._watermarks.get(source) is not None
            and self._watermarks[source].value >= boundary.value
            for source in self.expected_sources
        )

    def snapshot(self) -> WatermarkSnapshot:
        return WatermarkSnapshot(
            schema_version=1,
            expected_sources=self.expected_sources,
            source_watermarks=tuple(
                sorted(self._watermarks.items(), key=lambda item: str(item[0]))
            ),
            allowed_lateness_ns=self.allowed_lateness_ns,
            dataset_complete_through_ns=self._dataset_complete_through_ns,
        )

    @classmethod
    def restore(cls, snapshot: WatermarkSnapshot) -> WatermarkTracker:
        return cls(snapshot=snapshot)
