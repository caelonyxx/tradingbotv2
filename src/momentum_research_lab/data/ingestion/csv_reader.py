"""Streaming CSV row reader with explicit header and positional schemas."""

from __future__ import annotations

import csv
from collections.abc import Iterator
from dataclasses import dataclass
from typing import TextIO

from momentum_research_lab.data.ingestion.format_registry import (
    HEADER_ALIASES,
    REQUIRED_HEADER_FIELDS,
    CSVFormatProfile,
    normalize_header,
)


class CSVSchemaError(ValueError):
    """File-level CSV schema error with a stable code."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


@dataclass(frozen=True, slots=True)
class RawSourceRow:
    """One raw row; original header names and text are preserved."""

    row_number: int
    fields: tuple[tuple[str, str], ...]
    raw_fields: tuple[tuple[str, str], ...]
    ignored_fields: tuple[tuple[str, str], ...] = ()
    schema_error: str | None = None


def _canonical_header(value: str) -> str:
    for canonical, aliases in HEADER_ALIASES.items():
        if value == canonical or value in aliases:
            return canonical
    return f"extra:{value}"


class CSVReader:
    """Iterate rows without loading the source file into memory."""

    def iter_rows(self, stream: TextIO, profile: CSVFormatProfile) -> Iterator[RawSourceRow]:
        reader = csv.reader(stream, delimiter=profile.delimiter)
        if profile.has_header:
            yield from self._iter_headered(reader)
        else:
            yield from self._iter_positional(reader, profile)

    def _iter_headered(self, reader: Iterator[list[str]]) -> Iterator[RawSourceRow]:
        header = next(reader, None)
        if header is None:
            raise CSVSchemaError("EMPTY_CSV", "CSV file contains no header")
        normalized = tuple(normalize_header(item) for item in header)
        mapped = tuple(_canonical_header(item) for item in normalized)
        canonical_fields = [item for item in mapped if not item.startswith("extra:")]
        if len(canonical_fields) != len(set(canonical_fields)):
            raise CSVSchemaError(
                "AMBIGUOUS_HEADER", "multiple source columns map to one canonical field"
            )
        missing = REQUIRED_HEADER_FIELDS.difference(canonical_fields)
        if missing:
            raise CSVSchemaError(
                "MISSING_HEADER_FIELDS",
                f"CSV header is missing required fields: {', '.join(sorted(missing))}",
            )
        for row_number, values in enumerate(reader, start=2):
            raw_fields = tuple(
                (
                    header[index] if index < len(header) else f"extra_column_{index}",
                    value,
                )
                for index, value in enumerate(values)
            )
            if not values:
                yield RawSourceRow(row_number, (), raw_fields, schema_error="EMPTY_ROW")
                continue
            if len(values) != len(header):
                yield RawSourceRow(
                    row_number,
                    (),
                    raw_fields,
                    schema_error="FIELD_COUNT_MISMATCH",
                )
                continue
            fields = tuple(zip(mapped, values, strict=True))
            ignored = tuple(
                (name, value)
                for name, value in fields
                if name in {"ignore"} or name.startswith("extra:")
            )
            yield RawSourceRow(row_number, fields, raw_fields, ignored)

    def _iter_positional(
        self, reader: Iterator[list[str]], profile: CSVFormatProfile
    ) -> Iterator[RawSourceRow]:
        expected = profile.expected_field_count or len(profile.positional_fields)
        for row_number, values in enumerate(reader, start=1):
            raw_fields = tuple(
                (
                    profile.positional_fields[index]
                    if index < len(profile.positional_fields)
                    else f"extra_column_{index}",
                    value,
                )
                for index, value in enumerate(values)
            )
            if not values:
                yield RawSourceRow(
                    row_number, (), raw_fields, schema_error="EMPTY_ROW"
                )
                continue
            if len(values) != expected:
                yield RawSourceRow(
                    row_number,
                    (),
                    raw_fields,
                    schema_error="FIELD_COUNT_MISMATCH",
                )
                continue
            fields = tuple(
                (
                    _canonical_header(normalize_header(name)),
                    value,
                )
                for name, value in zip(
                    profile.positional_fields, values, strict=True
                )
            )
            ignored = tuple(
                (name, value) for name, value in fields if name in profile.ignored_field_names
            )
            yield RawSourceRow(row_number, fields, raw_fields, ignored)
