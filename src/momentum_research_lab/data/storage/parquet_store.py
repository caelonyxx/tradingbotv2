"""Partitioned immutable Parquet storage with schema and checksum verification."""

from __future__ import annotations

from collections import defaultdict
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import quote

import pyarrow as pa  # type: ignore[import-untyped]
import pyarrow.parquet as pq  # type: ignore[import-untyped]

from momentum_research_lab.data.storage.atomic_writer import AtomicFileWriter
from momentum_research_lab.data.storage.manifests import ParquetFileReference
from momentum_research_lab.data.storage.paths import StorageLayout
from momentum_research_lab.data.storage.schemas import (
    bars_to_table,
    table_to_bars,
    validate_arrow_schema,
)
from momentum_research_lab.domain.identifiers import DatasetId, DatasetRevisionId, InstrumentId
from momentum_research_lab.domain.market_data import DailyBar
from momentum_research_lab.domain.primitives import TimestampNs
from momentum_research_lab.infrastructure.hashing import sha256_file


class ParquetIntegrityError(RuntimeError):
    """Parquet bytes, schema or row counts do not match the immutable manifest."""


class ParquetStore:
    """Write UTC-year partitions and validate every file before atomic publication."""

    def __init__(
        self,
        layout: StorageLayout,
        *,
        writer: AtomicFileWriter | None = None,
        max_rows_per_file: int = 250_000,
    ) -> None:
        if max_rows_per_file < 1:
            raise ValueError("max_rows_per_file must be positive")
        self.layout = layout
        self.writer = writer or AtomicFileWriter(layout)
        self.max_rows_per_file = max_rows_per_file

    def write_bars(
        self,
        bars: tuple[DailyBar, ...] | list[DailyBar],
        *,
        dataset_id: DatasetId,
        revision_id: DatasetRevisionId,
    ) -> tuple[ParquetFileReference, ...]:
        if any(bar.revision_id != str(revision_id) for bar in bars):
            raise ValueError("all DailyBar records must carry the target revision_id")
        partitions: dict[tuple[str, str, str, int], list[DailyBar]] = defaultdict(list)
        for bar in bars:
            year = datetime.fromtimestamp(
                bar.bar_start_ns.value // 1_000_000_000,
                tz=UTC,
            ).year
            key = (
                str(bar.venue_id),
                str(bar.instrument_id),
                bar.interval.value,
                year,
            )
            partitions[key].append(bar)

        references: list[ParquetFileReference] = []
        for (venue, instrument, interval, year), records in sorted(partitions.items()):
            records.sort(key=lambda item: item.bar_start_ns.value)
            for part_index in range(0, len(records), self.max_rows_per_file):
                chunk = tuple(records[part_index : part_index + self.max_rows_per_file])
                part_number = part_index // self.max_rows_per_file
                relative_path = self._partition_path(
                    venue=venue,
                    instrument=instrument,
                    interval=interval,
                    year=year,
                    dataset_id=str(dataset_id),
                    revision_id=str(revision_id),
                    part_number=part_number,
                )
                table = bars_to_table(chunk)

                def generate(path: Path, table: pa.Table = table) -> None:
                    pq.write_table(
                        table,
                        path,
                        compression="zstd",
                        version="2.6",
                        write_statistics=True,
                    )

                def validate(
                    path: Path, expected_chunk: tuple[DailyBar, ...] = chunk
                ) -> None:
                    persisted = pq.read_table(path)
                    validate_arrow_schema(persisted.schema)
                    if persisted.num_rows != len(expected_chunk):
                        raise ParquetIntegrityError("Parquet row count changed during write")
                    round_trip = table_to_bars(persisted)
                    if round_trip != expected_chunk:
                        raise ParquetIntegrityError(
                            "Parquet round-trip changed canonical DailyBar values"
                        )

                result = self.writer.write_generated(
                    relative_path,
                    generate,
                    validator=validate,
                )
                references.append(
                    ParquetFileReference(
                        relative_path=result.relative_path,
                        sha256=result.sha256,
                        byte_size=result.byte_size,
                        record_count=len(chunk),
                        venue_id=chunk[0].venue_id,
                        instrument_id=chunk[0].instrument_id,
                        interval=chunk[0].interval,
                        year=year,
                    )
                )
        return tuple(references)

    def read_files(
        self,
        references: tuple[ParquetFileReference, ...] | list[ParquetFileReference],
        *,
        instrument_ids: tuple[InstrumentId, ...] = (),
        start_ns: TimestampNs | None = None,
        end_ns: TimestampNs | None = None,
    ) -> tuple[DailyBar, ...]:
        instrument_filter = {str(item) for item in instrument_ids}
        start_year = self._year(start_ns) if start_ns is not None else None
        end_year = self._year(end_ns) if end_ns is not None else None
        result: list[DailyBar] = []
        for reference in references:
            if instrument_filter and str(reference.instrument_id) not in instrument_filter:
                continue
            if start_year is not None and reference.year < start_year:
                continue
            if end_year is not None and reference.year > end_year:
                continue
            path = self.layout.resolve(reference.relative_path)
            if sha256_file(path) != reference.sha256:
                raise ParquetIntegrityError(f"Parquet SHA-256 mismatch: {reference.relative_path}")
            table = pq.read_table(path)
            validate_arrow_schema(table.schema)
            if table.num_rows != reference.record_count:
                raise ParquetIntegrityError(
                    f"Parquet row count mismatch: {reference.relative_path}"
                )
            result.extend(table_to_bars(table))
        filtered = [
            bar
            for bar in result
            if (start_ns is None or bar.bar_start_ns.value >= start_ns.value)
            and (end_ns is None or bar.bar_start_ns.value <= end_ns.value)
        ]
        filtered.sort(
            key=lambda item: (
                str(item.venue_id),
                str(item.instrument_id),
                item.interval.value,
                item.bar_start_ns.value,
                item.as_of_ingest_ns.value,
            )
        )
        return tuple(filtered)

    @staticmethod
    def _year(timestamp: TimestampNs) -> int:
        return datetime.fromtimestamp(
            timestamp.value // 1_000_000_000,
            tz=UTC,
        ).year

    @staticmethod
    def _partition_path(
        *,
        venue: str,
        instrument: str,
        interval: str,
        year: int,
        dataset_id: str,
        revision_id: str,
        part_number: int,
    ) -> str:
        return (
            "normalized/"
            f"venue={quote(venue, safe='-_.')}/"
            f"instrument={quote(instrument, safe='-_.')}/"
            f"interval={quote(interval, safe='-_.')}/"
            f"year={year}/"
            f"dataset={quote(dataset_id, safe='-_.')}/"
            f"revision={quote(revision_id, safe='-_.')}/"
            f"part-{part_number:05d}.parquet"
        )
