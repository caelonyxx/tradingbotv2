"""Immutable source-row candidates and structured parsing rejections."""

from __future__ import annotations

import re
from dataclasses import dataclass
from decimal import Decimal
from enum import StrEnum

from momentum_research_lab.domain.enums import MarketDataInterval

from momentum_research_lab.domain.identifiers import InstrumentId, SourceId, VenueId
from momentum_research_lab.domain.primitives import TimestampNs

_SHA256 = re.compile(r"^[0-9a-f]{64}$")


class TimestampUnit(StrEnum):
    """Explicit source timestamp representation."""

    ISO8601 = "iso8601"
    UNIX_SECONDS = "s"
    UNIX_MILLISECONDS = "ms"
    UNIX_MICROSECONDS = "us"
    UNIX_NANOSECONDS = "ns"


class TimestampRole(StrEnum):
    """Role of the declared source timestamp field."""

    BAR_OPEN = "BAR_OPEN"


class CloseTimeConvention(StrEnum):
    """Meaning of the source close-time field, when supplied."""

    UNSPECIFIED = "UNSPECIFIED"
    INCLUSIVE = "INCLUSIVE"
    EXCLUSIVE = "EXCLUSIVE"


class ParsingStatus(StrEnum):
    """Explicit parser disposition; quality acceptance is a later stage."""

    PARSED_CANDIDATE = "PARSED_CANDIDATE"
    REJECTED = "REJECTED"


class RowParseError(ValueError):
    """A row-level parse failure with a stable machine-readable code."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


@dataclass(frozen=True, slots=True)
class ParsedBarCandidate:
    """A syntactically parsed bar awaiting independent data-quality validation."""

    source_id: SourceId
    venue_id: VenueId
    instrument_id: InstrumentId
    source_file: str
    source_file_hash: str
    source_row_number: int
    source_format: str
    original_timestamp: str
    original_timestamp_unit: TimestampUnit
    timestamp_role: TimestampRole
    interval: MarketDataInterval
    close_time_convention: CloseTimeConvention
    bar_start_ns: TimestampNs
    open: Decimal
    high: Decimal
    low: Decimal
    close: Decimal
    base_volume: Decimal
    close_time_ns: TimestampNs | None = None
    quote_volume: Decimal | None = None
    trade_count: int | None = None
    taker_buy_base_volume: Decimal | None = None
    taker_buy_quote_volume: Decimal | None = None
    source_fields: tuple[tuple[str, str], ...] = ()
    ignored_fields: tuple[tuple[str, str], ...] = ()
    parsing_status: ParsingStatus = ParsingStatus.PARSED_CANDIDATE
    parser_version: str = "1.0.0"
    schema_version: int = 1

    def __post_init__(self) -> None:
        if self.parsing_status is not ParsingStatus.PARSED_CANDIDATE:
            raise ValueError("candidate must have PARSED_CANDIDATE status")
        if not self.source_file:
            raise ValueError("source_file must be nonempty")
        if not _SHA256.fullmatch(self.source_file_hash):
            raise ValueError("source_file_hash must be lowercase SHA-256")
        if self.source_row_number < 1:
            raise ValueError("source_row_number must be positive")
        if not self.source_format:
            raise ValueError("source_format must be nonempty")
        if self.schema_version < 1:
            raise ValueError("schema_version must be positive")
        if not self.parser_version:
            raise ValueError("parser_version must be nonempty")
        numeric_values = (
            self.open,
            self.high,
            self.low,
            self.close,
            self.base_volume,
            self.quote_volume,
            self.taker_buy_base_volume,
            self.taker_buy_quote_volume,
        )
        if any(value is not None and not value.is_finite() for value in numeric_values):
            raise ValueError("parsed candidate values must be finite")


@dataclass(frozen=True, slots=True)
class RejectedSourceRecord:
    """A row that could not be parsed; raw values and provenance are retained."""

    source_id: SourceId
    venue_id: VenueId
    instrument_id: InstrumentId
    source_file: str
    source_file_hash: str
    source_row_number: int
    source_format: str
    raw_values: tuple[tuple[str, str], ...]
    error_code: str
    message: str
    parsing_status: ParsingStatus = ParsingStatus.REJECTED
    parser_version: str = "1.0.0"
    schema_version: int = 1

    def __post_init__(self) -> None:
        if not _SHA256.fullmatch(self.source_file_hash):
            raise ValueError("source_file_hash must be lowercase SHA-256")
        if self.source_row_number < 1:
            raise ValueError("source_row_number must be positive")
        if self.parsing_status is not ParsingStatus.REJECTED:
            raise ValueError("rejection must have REJECTED status")
        if not self.error_code or not self.message:
            raise ValueError("rejection requires an error code and message")
