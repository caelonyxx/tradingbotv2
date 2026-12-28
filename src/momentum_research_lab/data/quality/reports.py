"""Immutable machine-readable quality reports and quarantine records."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from enum import StrEnum

from momentum_research_lab.data.ingestion.records import (
    ParsedBarCandidate,
    RejectedSourceRecord,
)
from momentum_research_lab.data.quality.anomalies import QualityAnomaly
from momentum_research_lab.domain.identifiers import (
    DatasetId,
    DatasetRevisionId,
    InstrumentId,
)
from momentum_research_lab.domain.primitives import TimestampNs


class AcceptanceStatus(StrEnum):
    ACCEPTED = "ACCEPTED"
    ACCEPTED_WITH_WARNINGS = "ACCEPTED_WITH_WARNINGS"
    REJECTED = "REJECTED"
    INCOMPLETE = "INCOMPLETE"


@dataclass(frozen=True, slots=True)
class InstrumentCoverage:
    instrument_id: InstrumentId
    coverage_start_ns: TimestampNs
    coverage_end_ns: TimestampNs
    valid_rows: int
    missing_intervals: int


@dataclass(frozen=True, slots=True)
class QuarantinedCandidate:
    candidate: ParsedBarCandidate
    anomaly_codes: tuple[str, ...]

    def __post_init__(self) -> None:
        if not self.anomaly_codes:
            raise ValueError("quarantined candidate requires at least one reason")


@dataclass(frozen=True, slots=True)
class DataQualityReport:
    dataset_id: DatasetId | None
    revision_id: DatasetRevisionId | None
    total_source_rows: int
    valid_rows: int
    invalid_rows: int
    quarantined_rows: int
    exact_duplicates: int
    conflicting_duplicates: int
    missing_intervals: int
    out_of_order_records: int
    invalid_timestamp_count: int
    invalid_price_count: int
    invalid_volume_count: int
    coverage_start_ns: TimestampNs | None
    coverage_end_ns: TimestampNs | None
    per_instrument_coverage: tuple[InstrumentCoverage, ...]
    ruleset_version: str
    acceptance_status: AcceptanceStatus
    processing_timestamp_ns: TimestampNs
    anomaly_counts: tuple[tuple[str, int], ...]

    def __post_init__(self) -> None:
        counts = (
            self.total_source_rows,
            self.valid_rows,
            self.invalid_rows,
            self.quarantined_rows,
            self.exact_duplicates,
            self.conflicting_duplicates,
            self.missing_intervals,
            self.out_of_order_records,
            self.invalid_timestamp_count,
            self.invalid_price_count,
            self.invalid_volume_count,
        )
        if any(value < 0 for value in counts):
            raise ValueError("quality report counts must be nonnegative")
        if self.valid_rows + self.invalid_rows > self.total_source_rows:
            raise ValueError("valid and invalid rows cannot exceed source rows")
        if not self.ruleset_version.strip():
            raise ValueError("ruleset_version must be nonempty")


@dataclass(frozen=True, slots=True)
class QualityValidationResult:
    accepted_candidates: tuple[ParsedBarCandidate, ...]
    quarantined_candidates: tuple[QuarantinedCandidate, ...]
    rejected_source_records: tuple[RejectedSourceRecord, ...]
    anomalies: tuple[QualityAnomaly, ...]
    report: DataQualityReport
