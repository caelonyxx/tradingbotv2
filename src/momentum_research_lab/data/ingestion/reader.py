"""Bounded streaming orchestration for declared historical CSV formats."""

from __future__ import annotations

import zipfile
from collections import Counter
from collections.abc import Callable, Iterator
from decimal import Decimal
from pathlib import Path
from typing import TextIO

from momentum_research_lab.data.ingestion.archive_reader import (
    ArchiveReader,
)
from momentum_research_lab.data.ingestion.csv_reader import CSVReader, RawSourceRow
from momentum_research_lab.data.ingestion.format_registry import (
    CSVFormatProfile,
    FormatRegistry,
    build_default_registry,
)
from momentum_research_lab.data.ingestion.numeric_parser import (
    NumericParseError,
    parse_decimal,
    parse_integer,
)
from momentum_research_lab.data.ingestion.records import (
    ParsedBarCandidate,
    RejectedSourceRecord,
    RowParseError,
)
from momentum_research_lab.data.ingestion.results import IngestionBatch, IngestionResult
from momentum_research_lab.data.ingestion.timestamp_parser import (
    TimestampParseError,
    parse_timestamp,
)
from momentum_research_lab.domain.identifiers import InstrumentId, SourceId, VenueId
from momentum_research_lab.infrastructure.clock import Clock, SystemClock
from momentum_research_lab.infrastructure.hashing import sha256_file

PARSER_VERSION = "1.0.0"
INGESTION_SCHEMA_VERSION = 1


class IngestionFileError(RuntimeError):
    """File-level ingestion failure with a stable machine-readable code."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


class HistoricalFileReader:
    """Stream CSV or safe ZIP members into bounded parsed-candidate batches."""

    def __init__(
        self,
        *,
        registry: FormatRegistry | None = None,
        csv_reader: CSVReader | None = None,
        archive_reader: ArchiveReader | None = None,
        clock: Clock | None = None,
        batch_size: int = 10_000,
    ) -> None:
        if isinstance(batch_size, bool) or batch_size < 1:
            raise ValueError("batch_size must be a positive integer")
        self.registry = registry or build_default_registry()
        self.csv_reader = csv_reader or CSVReader()
        self.archive_reader = archive_reader or ArchiveReader()
        self.clock = clock or SystemClock()
        self.batch_size = batch_size

    def iter_batches(
        self,
        path: str | Path,
        *,
        profile_name: str,
        source_id: SourceId,
        venue_id: VenueId,
        instrument_id: InstrumentId,
        source_file_hash: str | None = None,
    ) -> Iterator[IngestionBatch]:
        """Yield bounded batches in source order without retaining prior batches."""
        source_path = Path(path)
        profile = self.registry.get(profile_name)
        digest = source_file_hash or sha256_file(source_path)
        batch_index = 0
        candidates: list[ParsedBarCandidate] = []
        rejected: list[RejectedSourceRecord] = []
        for source_file, stream in self._iter_streams(source_path, profile):
            for row in self.csv_reader.iter_rows(stream, profile):
                candidate, rejection = self._parse_row(
                    row,
                    source_id=source_id,
                    venue_id=venue_id,
                    instrument_id=instrument_id,
                    source_file=source_file,
                    source_file_hash=digest,
                    profile=profile,
                )
                if candidate is not None:
                    candidates.append(candidate)
                elif rejection is not None:
                    rejected.append(rejection)
                if len(candidates) + len(rejected) >= self.batch_size:
                    yield IngestionBatch(batch_index, tuple(candidates), tuple(rejected))
                    batch_index += 1
                    candidates.clear()
                    rejected.clear()
        if candidates or rejected:
            yield IngestionBatch(batch_index, tuple(candidates), tuple(rejected))
        if sha256_file(source_path) != digest:
            raise IngestionFileError(
                "SOURCE_CHANGED_DURING_INGESTION",
                "source file changed while it was being ingested",
            )

    def ingest_file(
        self,
        path: str | Path,
        *,
        profile_name: str,
        source_id: SourceId,
        venue_id: VenueId,
        instrument_id: InstrumentId,
        on_batch: Callable[[IngestionBatch], None] | None = None,
    ) -> IngestionResult:
        """Consume the stream through an optional batch sink and return its summary."""
        source_path = Path(path)
        started = self.clock.now_ns()
        digest = sha256_file(source_path)
        rows_read = 0
        rows_parsed = 0
        rows_rejected = 0
        error_counts: Counter[str] = Counter()
        for batch in self.iter_batches(
            source_path,
            profile_name=profile_name,
            source_id=source_id,
            venue_id=venue_id,
            instrument_id=instrument_id,
            source_file_hash=digest,
        ):
            rows_read += batch.rows_read
            rows_parsed += len(batch.candidates)
            rows_rejected += len(batch.rejected)
            error_counts.update(item.error_code for item in batch.rejected)
            if on_batch is not None:
                on_batch(batch)
        completed = self.clock.now_ns()
        return IngestionResult(
            source_id=source_id,
            files_processed=1,
            rows_read=rows_read,
            rows_parsed=rows_parsed,
            rows_accepted_for_validation=rows_parsed,
            rows_rejected=rows_rejected,
            # Duplicate identity resolution belongs to the Stage 3.2 quality engine.
            duplicate_candidates=0,
            parsing_error_counts=tuple(sorted(error_counts.items())),
            source_file_hashes=(digest,),
            processing_started_at_ns=started,
            processing_completed_at_ns=completed,
            parser_version=PARSER_VERSION,
            schema_version=INGESTION_SCHEMA_VERSION,
        )

    def _iter_streams(self, path: Path, profile: CSVFormatProfile) -> Iterator[tuple[str, TextIO]]:
        if path.suffix.lower() == ".zip" or zipfile.is_zipfile(path):
            for member, stream in self.archive_reader.iter_csv_members(
                path, encoding=profile.encoding
            ):
                yield f"{path}!{member.name}", stream
            return
        with path.open("r", encoding=profile.encoding, newline="") as stream:
            yield str(path), stream

    @staticmethod
    def _parse_row(
        row: RawSourceRow,
        *,
        source_id: SourceId,
        venue_id: VenueId,
        instrument_id: InstrumentId,
        source_file: str,
        source_file_hash: str,
        profile: CSVFormatProfile,
    ) -> tuple[ParsedBarCandidate | None, RejectedSourceRecord | None]:
        fields = dict(row.fields)
        try:
            if row.schema_error is not None:
                raise RowParseError(row.schema_error, row.schema_error)
            timestamp_text = fields.get("timestamp")
            if timestamp_text is None or not timestamp_text.strip():
                raise RowParseError("MISSING_TIMESTAMP", "mandatory bar timestamp is missing")
            bar_start = parse_timestamp(
                timestamp_text,
                profile.timestamp_unit,
                timestamp_format=profile.timestamp_format,
            )
            close_time_text = fields.get("close_time")
            close_time = (
                parse_timestamp(
                    close_time_text,
                    profile.timestamp_unit,
                    timestamp_format=profile.timestamp_format,
                )
                if close_time_text and close_time_text.strip()
                else None
            )
            open_value = HistoricalFileReader._parse_decimal(fields.get("open", ""), profile)
            high_value = HistoricalFileReader._parse_decimal(fields.get("high", ""), profile)
            low_value = HistoricalFileReader._parse_decimal(fields.get("low", ""), profile)
            close_value = HistoricalFileReader._parse_decimal(fields.get("close", ""), profile)
            base_volume = HistoricalFileReader._parse_decimal(
                fields.get("base_volume", ""), profile
            )
            quote_volume = HistoricalFileReader._optional_decimal(fields, "quote_volume", profile)
            taker_buy_base = HistoricalFileReader._optional_decimal(
                fields, "taker_buy_base_volume", profile
            )
            taker_buy_quote = HistoricalFileReader._optional_decimal(
                fields, "taker_buy_quote_volume", profile
            )
            trade_count_text = fields.get("trade_count")
            trade_count = (
                parse_integer(trade_count_text)
                if trade_count_text and trade_count_text.strip()
                else None
            )
            return (
                ParsedBarCandidate(
                    source_id=source_id,
                    venue_id=venue_id,
                    instrument_id=instrument_id,
                    source_file=source_file,
                    source_file_hash=source_file_hash,
                    source_row_number=row.row_number,
                    source_format=profile.name,
                    original_timestamp=timestamp_text,
                    original_timestamp_unit=profile.timestamp_unit,
                    timestamp_role=profile.timestamp_role,
                    interval=profile.interval,
                    close_time_convention=profile.close_time_convention,
                    bar_start_ns=bar_start,
                    open=open_value,
                    high=high_value,
                    low=low_value,
                    close=close_value,
                    base_volume=base_volume,
                    close_time_ns=close_time,
                    quote_volume=quote_volume,
                    trade_count=trade_count,
                    taker_buy_base_volume=taker_buy_base,
                    taker_buy_quote_volume=taker_buy_quote,
                    source_fields=row.raw_fields,
                    ignored_fields=row.ignored_fields,
                    parser_version=PARSER_VERSION,
                    schema_version=INGESTION_SCHEMA_VERSION,
                ),
                None,
            )
        except (RowParseError, NumericParseError, TimestampParseError) as exc:
            return (
                None,
                RejectedSourceRecord(
                    source_id=source_id,
                    venue_id=venue_id,
                    instrument_id=instrument_id,
                    source_file=source_file,
                    source_file_hash=source_file_hash,
                    source_row_number=row.row_number,
                    source_format=profile.name,
                    raw_values=row.raw_fields,
                    error_code=getattr(exc, "code", "ROW_PARSE_ERROR"),
                    message=str(exc),
                    parser_version=PARSER_VERSION,
                    schema_version=INGESTION_SCHEMA_VERSION,
                ),
            )

    @staticmethod
    def _parse_decimal(value: str, profile: CSVFormatProfile) -> Decimal:
        return parse_decimal(
            value,
            thousands_separator=profile.thousands_separator,
            allow_scientific_notation=profile.allow_scientific_notation,
            max_decimal_places=profile.max_decimal_places,
        )

    @staticmethod
    def _optional_decimal(
        fields: dict[str, str],
        field_name: str,
        profile: CSVFormatProfile,
    ) -> Decimal | None:
        value = fields.get(field_name)
        if value is None or not value.strip():
            return None
        return HistoricalFileReader._parse_decimal(value, profile)
