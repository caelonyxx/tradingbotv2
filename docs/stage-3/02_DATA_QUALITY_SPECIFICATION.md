# Stage 3.2 — Data Quality, Validation and Anomaly Engine

## Scope and boundary

This chunk validates Stage 3.1 `ParsedBarCandidate` records. Parsing success is not data-quality acceptance. This layer does not create a second canonical `DailyBar` type, persist datasets, perform source retrieval, or mutate source observations. Accepted candidates remain candidates for the later normalization/storage boundary.

## Validation levels

- **Syntax:** supplied by Stage 3.1; parser rejections are retained in the quality result.
- **Record semantics:** finite positive OHLC prices; high/low containment; finite nonnegative base/quote volumes; nonnegative trade counts; taker-buy volume bounds; UTC daily alignment; declared daily close-time semantics.
- **Dataset semantics:** duplicate identity, conflicting observations, source-row ordering and expected daily coverage.
- **Provenance:** source ID, file hash, row, format, timestamp role/unit and parser/schema versions remain attached to candidate or rejection records. The quality engine does not rewrite provenance.

## Duplicate policy

The identity key is `(venue_id, instrument_id, interval, bar_start_ns)`.

- Identical market observations sharing a key are reduced to one accepted candidate. A `DUPLICATE_IDENTICAL` anomaly records the suppression; source provenance remains available through the input candidates and anomaly references.
- Conflicting observations sharing a key are quarantined as a group. No last-row-wins policy is used.
- Source identity and row number are not part of the bar key. Equal observations from separate source files are still duplicates, not independent bars.

## Missing intervals and ordering

The initial detector supports UTC daily bars only. Expected start/end boundaries, when supplied, are inclusive bar-start timestamps. Otherwise, detection is limited to the observed range for each venue/instrument/interval group. Missing intervals are reported; no OHLCV records are generated or forward-filled.

Out-of-order source rows are counted and reported, but valid observations are sorted deterministically in the returned accepted sequence. Source row numbers are preserved. This is file ordering, not an exchange sequence assertion.

## Acceptance policy

The policy is explicit and configurable:

- Invalid semantic records, syntax rejections and unresolved conflicting duplicate keys produce `REJECTED`.
- A dataset with no records is `INCOMPLETE` when nonempty data is required.
- Documented gaps and suppressed identical duplicates produce `ACCEPTED_WITH_WARNINGS` by default. A caller may set `fail_on_missing_intervals=True` to reject gaps.
- A clean nonempty dataset is `ACCEPTED`.

No universal missing-data percentage threshold is invented. Dataset-specific boundaries and acceptance requirements are supplied by the caller.

## Anomaly and quarantine records

Anomalies are immutable and include stable ID, code, severity, source/dataset/instrument identity, source file/row, affected timestamp, detection timestamp, description, raw-value reference and disposition. Quarantined candidates preserve the original immutable candidate and all anomaly codes. Stage 3.1 syntax rejections are returned separately and are not silently dropped.

## Known scope limitations

- The Stage 2 interval enum currently exposes only `1d`; gap detection is deliberately limited to that interval.
- Instrument-specific listing/trading eligibility and source-coverage facts are not yet supplied by the Stage 3.5 metadata registry. The detector therefore does not infer an exchange outage or distinguish no-trade intervals from unknown causes.
- Persistence of quarantine and quality reports belongs to Stage 3.4 storage. This chunk returns immutable, serializable domain records only.
- A source-level checksum status is represented by Stage 3.1 file hash/provenance; verification against a provider checksum is owned by Stage 3.3.

## Validation evidence

CI is the acceptance gate. The Stage 3.2 PR must pass the Python 3.11/3.12/3.13 matrix, all tests, Ruff lint/format and strict mypy before merge.
