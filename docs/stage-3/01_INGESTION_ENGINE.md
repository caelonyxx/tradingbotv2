# Stage 3.1 — CSV and Historical File Ingestion Engine

## Status

Implementation draft. This chunk parses declared historical CSV formats into immutable candidates or structured rejections. Data-quality acceptance is a separate Stage 3.2 decision.

## Package surface

- data.ingestion.records: TimestampUnit, ParsedBarCandidate, RejectedSourceRecord and row parse failures.
- data.ingestion.results: bounded IngestionBatch and immutable IngestionResult.
- data.ingestion.timestamp_parser: explicit ISO-8601 and epoch unit conversion.
- data.ingestion.numeric_parser: exact Decimal and integer parsing.
- data.ingestion.format_registry: named CSV profiles and unambiguous header aliases.
- data.ingestion.csv_reader: streaming headered and positional CSV row parsing.
- data.ingestion.archive_reader: ZIP integrity, path/type/size/ratio checks and direct CSV member streaming.
- data.ingestion.reader: batch orchestration, provenance hashing and structured row rejection.

## Supported named profiles

- headered_ohlcv_iso8601
- headered_ohlcv_unix_s
- headered_ohlcv_unix_ms
- headered_ohlcv_unix_us
- headered_ohlcv_unix_ns
- binance_spot_kline_ms
- binance_spot_kline_us

A profile declares timestamp unit, delimiter, encoding, header/positional layout, decimal separator policy, scientific notation policy and precision policy. Unknown formats are rejected; no timestamp magnitude guessing or arbitrary file inference is performed.

The Binance positional profile validates exactly twelve fields. It preserves open time, OHLC, base volume, close time, quote volume, trade count, taker-buy base volume and taker-buy quote volume. The Ignore field is retained in source provenance and explicitly excluded from the canonical candidate fields only after the declared schema is validated.

## Header normalization

Headers are normalized for BOM, case, leading/trailing whitespace, underscores, hyphens and repeated whitespace. Aliases are unambiguous. Quote-volume aliases never map to base volume. If multiple columns map to the same canonical field, the file schema is rejected rather than silently choosing one.

Unknown source fields remain in raw provenance. They are not silently discarded.

## Timestamp contract

Timestamp units are mandatory profile metadata:

- ISO-8601 with explicit timezone offset.
- Unix seconds.
- Unix milliseconds.
- Unix microseconds.
- Unix nanoseconds.

Numeric values must be unsigned integer text. Conversion uses integer multiplication only. Nanosecond overflow beyond signed 64-bit range is rejected. ISO-8601 fractional seconds retain up to nine digits. Naive timestamps and ambiguous numeric units are rejected.

Binance Spot public archive profiles distinguish milliseconds from microseconds explicitly. The source adapter will choose the profile using documented archive era/request headers; this generic parser does not infer the unit from magnitude.

## Numeric contract

Prices and volumes parse directly from source text to Decimal. Binary floats, NaN, infinity, empty mandatory fields and invalid grouping are rejected. Thousands separators and scientific notation are accepted only when the selected profile explicitly permits them. Precision limits reject rather than round. Original text remains in raw source fields.

## Candidate and rejection contract

A ParsedBarCandidate contains typed source/venue/instrument identities, source file and SHA-256, source row, source format, original timestamp and unit, parsed timestamp, exact OHLCV values, optional quote volume/trade count/taker-buy volumes/close time, raw source fields, ignored source fields, parser version and schema version.

A RejectedSourceRecord preserves source identity, file hash, row number, format, raw values, stable error code, message and parser/schema versions.

A parsed candidate carries PARSED_CANDIDATE status and is only accepted for downstream quality validation. A rejection carries REJECTED status. Trade-count sign, price positivity, OHLC relationships and volume sign are semantic checks for Stage 3.2. No OHLC semantic validation, duplicate resolution or dataset acceptance occurs in this chunk.

## Streaming and resource behavior

HistoricalFileReader yields bounded IngestionBatch objects in deterministic source order. It does not retain prior batches. ingest_file can send each batch to an explicit sink and returns an immutable IngestionResult with row counts, parsing error counts, source hashes, processing timestamps and parser/schema versions. The source SHA-256 is checked again after complete iteration; a changed file raises SOURCE_CHANGED_DURING_INGESTION. Callback batches are provisional until ingest_file returns successfully, so downstream persistence must stage them and commit only after the result is returned.

Duplicate source rows are deliberately preserved. duplicate_candidates is zero at the parser boundary because identity/conflict classification belongs to the Stage 3.2 quality engine; no last-row-wins behavior is applied.

## ZIP safety

ZIP members are never extracted. The archive reader validates member count, safe relative paths, regular file types, CSV extensions, per-member and total decompressed size, compression ratio and CRC integrity before streaming. Path traversal, symlinks, unexpected file types, corrupt archives and excessive expansion are rejected. Multiple supported CSV members are streamed in archive order.

## Test coverage

Tests cover timestamp units and nanosecond precision, overflow, explicit timezone, exact Decimal parsing, separators and precision, all header aliases, BOM/normalization, quote/base-volume distinction, headerless Binance mapping, field-count errors, malformed rows, duplicate preservation, streaming batch boundaries, deterministic repeated ingestion, signed trade-count syntax, source-mutation detection, multiple ZIP members, CRC/archive corruption, path traversal, symlinks, unexpected file types, decompressed-size and compression-ratio limits, cancellation cleanup and no extraction.
