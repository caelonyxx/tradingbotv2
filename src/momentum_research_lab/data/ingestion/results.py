"""Typed, immutable ingestion batches and run summaries."""

from __future__ import annotations

from dataclasses import dataclass

from momentum_research_lab.domain.identifiers import SourceId
from momentum_research_lab.domain.primitives import TimestampNs
from momentum_research_lab.data.ingestion.records import (
    ParsedBarCandidate,
    RejectedSourceRecord,
)


@dataclass(frozen=True, slots=True)
class IngestionBatch:
    """One bounded batch; parsed candidates are not yet quality-accepted bars."""

    batch_index: int
    candidates: tuple[ParsedBarCandidate, ...]
    rejected: tuple[RejectedSourceRecord, ...]

    def __post_init__(self) -> None:
        if self.batch_index < 0:
            raise ValueError("batch_index must be nonnegative")

    @property
    def rows_read(self) -> int:
        return len(self.candidates) + len(self.rejected)


@dataclass(frozen=True, slots=True)
class IngestionResult:
    """Immutable summary of one input file or archive ingestion session."""

    source_id: SourceId
    files_processed: int
    rows_read: int
    rows_parsed: int
    rows_accepted_for_validation: int
    rows_rejected: int
    duplicate_candidates: int
    parsing_error_counts: tuple[tuple[str, int], ...]
    source_file_hashes: tuple[str, ...]
    processing_started_at_ns: TimestampNs
    processing_completed_at_ns: TimestampNs
    parser_version: str
    schema_version: int

    def __post_init__(self) -> None:
        counts = (
            self.files_processed,
            self.rows_read,
            self.rows_parsed,
            self.rows_accepted_for_validation,
            self.rows_rejected,
            self.duplicate_candidates,
        )
        if any(value < 0 for value in counts):
            raise ValueError("ingestion counts must be nonnegative")
        if self.rows_read != self.rows_parsed + self.rows_rejected:
            raise ValueError("rows_read must equal parsed plus rejected rows")
        if self.rows_accepted_for_validation != self.rows_parsed:
            raise ValueError("parsed rows are candidates awaiting quality validation")
        if self.processing_completed_at_ns.value < self.processing_started_at_ns.value:
            raise ValueError("processing completion cannot precede start")
        if self.schema_version < 1:
            raise ValueError("schema_version must be positive")
