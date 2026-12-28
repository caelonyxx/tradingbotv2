"""Strict point-in-time revision selection for canonical market observations."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Generic, TypeVar

from momentum_research_lab.domain.identifiers import InstrumentId, SourceId
from momentum_research_lab.domain.primitives import TimestampNs

T = TypeVar("T")


@dataclass(frozen=True, slots=True)
class PITCandidate(Generic[T]):
    """PIT metadata wrapper around an existing canonical domain record."""

    record: T
    instrument_id: InstrumentId
    source_id: SourceId
    valid_from_ns: TimestampNs
    valid_to_ns: TimestampNs | None
    knowledge_ts_ns: TimestampNs | None
    as_of_ingest_ns: TimestampNs
    revision_seq: int
    retracted: bool = False
    record_type: str = "BAR"

    def __post_init__(self) -> None:
        if self.valid_to_ns is not None and self.valid_to_ns.value <= self.valid_from_ns.value:
            raise ValueError("valid_to_ns must be greater than valid_from_ns")
        if self.revision_seq < 0:
            raise ValueError("revision_seq must be nonnegative")
        if not self.record_type.strip():
            raise ValueError("record_type must be nonempty")


@dataclass(frozen=True, slots=True)
class PITQueryResult(Generic[T]):
    decision_ts_ns: TimestampNs
    snapshot_cutoff_ns: TimestampNs
    records: tuple[T, ...]
    excluded_unknown_availability: int
    excluded_future_knowledge: int
    excluded_after_snapshot: int


class PointInTimeSelector:
    """Apply both knowledge and immutable snapshot cutoffs before revision selection."""

    @staticmethod
    def select(
        candidates: tuple[PITCandidate[T], ...] | list[PITCandidate[T]],
        *,
        decision_ts_ns: TimestampNs,
        snapshot_cutoff_ns: TimestampNs,
        instrument_ids: tuple[InstrumentId, ...] = (),
        start_ns: TimestampNs | None = None,
        end_ns: TimestampNs | None = None,
    ) -> PITQueryResult[T]:
        allowed = {str(item) for item in instrument_ids}
        selected: dict[tuple[str, str, str, int], PITCandidate[T]] = {}
        unknown = future = after_snapshot = 0
        for candidate in candidates:
            if allowed and str(candidate.instrument_id) not in allowed:
                continue
            if candidate.valid_from_ns.value > decision_ts_ns.value:
                continue
            if (
                candidate.valid_to_ns is not None
                and decision_ts_ns.value >= candidate.valid_to_ns.value
            ):
                continue
            if start_ns is not None and candidate.valid_from_ns.value < start_ns.value:
                continue
            if end_ns is not None and candidate.valid_from_ns.value > end_ns.value:
                continue
            knowledge_ts_ns = candidate.knowledge_ts_ns
            if knowledge_ts_ns is None:
                unknown += 1
                continue
            if knowledge_ts_ns.value > decision_ts_ns.value:
                future += 1
                continue
            if candidate.as_of_ingest_ns.value > snapshot_cutoff_ns.value:
                after_snapshot += 1
                continue
            key = (
                candidate.record_type,
                str(candidate.instrument_id),
                str(candidate.source_id),
                candidate.valid_from_ns.value,
            )
            current = selected.get(key)
            if current is None:
                selected[key] = candidate
                continue
            current_knowledge_ts_ns = current.knowledge_ts_ns
            assert current_knowledge_ts_ns is not None
            candidate_order = (knowledge_ts_ns.value, candidate.revision_seq)
            current_order = (current_knowledge_ts_ns.value, current.revision_seq)
            if candidate_order > current_order:
                selected[key] = candidate
            elif candidate_order == current_order and candidate != current:
                raise ValueError("ambiguous PIT candidates share the same revision tie-break key")
        visible = [item for item in selected.values() if not item.retracted]
        visible.sort(
            key=lambda item: (
                item.record_type,
                str(item.instrument_id),
                str(item.source_id),
                item.valid_from_ns.value,
                item.knowledge_ts_ns.value if item.knowledge_ts_ns is not None else -1,
                item.revision_seq,
            )
        )
        records = tuple(item.record for item in visible)
        return PITQueryResult(
            decision_ts_ns=decision_ts_ns,
            snapshot_cutoff_ns=snapshot_cutoff_ns,
            records=records,
            excluded_unknown_availability=unknown,
            excluded_future_knowledge=future,
            excluded_after_snapshot=after_snapshot,
        )
