"""Stable, immutable quality anomaly records."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from momentum_research_lab.domain.identifiers import DatasetId, InstrumentId, SourceId
from momentum_research_lab.domain.primitives import TimestampNs


class QualityAnomalyCode(StrEnum):
    INVALID_PRICE = "INVALID_PRICE"
    INVALID_OHLC_RELATIONSHIP = "INVALID_OHLC_RELATIONSHIP"
    INVALID_VOLUME = "INVALID_VOLUME"
    INVALID_TRADE_COUNT = "INVALID_TRADE_COUNT"
    INVALID_TAKER_BUY_VOLUME = "INVALID_TAKER_BUY_VOLUME"
    BAR_ALIGNMENT_ERROR = "BAR_ALIGNMENT_ERROR"
    INVALID_CLOSE_TIME = "INVALID_CLOSE_TIME"
    DUPLICATE_IDENTICAL = "DUPLICATE_IDENTICAL"
    DUPLICATE_CONFLICT = "DUPLICATE_CONFLICT"
    OUT_OF_ORDER_RECORD = "OUT_OF_ORDER_RECORD"
    MISSING_INTERVAL = "MISSING_INTERVAL"
    UNEXPECTED_INTERVAL = "UNEXPECTED_INTERVAL"
    INVALID_SOURCE_PROVENANCE = "INVALID_SOURCE_PROVENANCE"


class AnomalySeverity(StrEnum):
    INFO = "INFO"
    WARNING = "WARNING"
    ERROR = "ERROR"
    CRITICAL = "CRITICAL"


class AnomalyDisposition(StrEnum):
    ACCEPTED_WITH_WARNING = "ACCEPTED_WITH_WARNING"
    QUARANTINED = "QUARANTINED"
    REJECTED = "REJECTED"
    DUPLICATE_SUPPRESSED = "DUPLICATE_SUPPRESSED"
    REQUIRES_REVIEW = "REQUIRES_REVIEW"


@dataclass(frozen=True, slots=True)
class QualityAnomaly:
    anomaly_id: str
    anomaly_code: QualityAnomalyCode
    severity: AnomalySeverity
    source_id: SourceId
    dataset_id: DatasetId | None
    instrument_id: InstrumentId
    source_file: str
    source_row: int
    affected_timestamp_ns: TimestampNs | None
    detection_timestamp_ns: TimestampNs
    description: str
    raw_value_reference: str
    disposition: AnomalyDisposition

    def __post_init__(self) -> None:
        if not self.anomaly_id or not self.description:
            raise ValueError("anomaly identity and description must be nonempty")
        if self.source_row < 1:
            raise ValueError("source_row must be positive")
        if not self.source_file:
            raise ValueError("source_file must be nonempty")
