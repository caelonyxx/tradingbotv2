# Stage 3.4 — Immutable Parquet and Point-in-Time Storage

## Scope

This chunk provides the immutable raw and normalized storage foundation, versioned manifests, dataset discovery, and point-in-time selection primitives. It does not implement a strategy-specific data API or Stage 4 scheduling/replay.

## Storage layers

- **Raw:** exact source bytes are stored under a source-scoped SHA-256 content-addressed path. Existing objects are never overwritten with different bytes.
- **Normalized:** canonical `DailyBar` rows are written to explicit Arrow-schema Parquet partitions. Writes are validated before atomic publication; file references include SHA-256 and row counts.
- **Quarantine:** quality-engine records can be persisted as immutable canonical JSON batches with a content digest.
- **Manifest:** `DatasetManifest` is the authoritative versioned dataset record. The catalog verifies its bytes against the registered digest.
- **Catalog:** a small local manifest-backed JSON index supports dataset/revision discovery and filtering. The index is rebuildable and is not market-data truth.

The storage root is supplied by `PathsConfig.data_root`; no machine-specific absolute path is embedded. A single-writer lock protects catalog updates.

## Revision identity

`RevisionInputs` covers source hashes, parser, validator and adapter versions, normalization configuration hash, and storage schema version. `create_revision_id` hashes the canonical representation of those inputs. An exact replay produces the same identity; a change to any declared input produces a different identity. `compare_bar_revisions` reports added, removed and changed natural bar keys without mutating either revision.

A corrected source must be stored as a new raw object and normalized revision. Existing immutable files and manifests are not replaced.

## Time and point-in-time semantics

Keep these time domains distinct:

- **Valid time:** the market interval represented by the record.
- **Knowledge time:** `knowledge_ts_ns`, the earliest decision time at which the information is permitted to be visible.
- **Logical availability / ingestion cutoff:** `as_of_ingest_ns`, the record's logical availability timestamp used by strict PIT selection. `physical_ingested_at_ns` is separate operational provenance and must not replace it.
- **Snapshot cutoff:** `snapshot_cutoff_ns`, the immutable cutoff defining which ingested records belong to the query snapshot.
- **Source publication:** `source_published_at_ns`, only when the source supplies authoritative evidence.

A strict PIT query filters candidates **before** revision selection:

1. `knowledge_ts_ns <= decision_ts_ns`.
2. `as_of_ingest_ns <= snapshot_cutoff_ns`.
3. Apply valid-time containment (`valid_from_ns <= decision_ts_ns < valid_to_ns`, with an open-ended `valid_to_ns` when absent) and the requested instrument/range filters.
4. For each natural key `(record_type, instrument_id, source_id, valid_from_ns)`, select the greatest eligible `(knowledge_ts_ns, revision_seq)`.
5. Equal revision tie-break keys with conflicting candidate content are rejected as ambiguous.
6. If that selected revision is retracted, the key is absent. If no eligible candidate exists, it is absent; do not substitute a newer revision.

Unknown knowledge time is excluded from strict PIT queries and counted in the result. Modeled availability must be explicitly identified by its model and parameters; it must not be represented as observed availability.

## Query modes

- **Strict PIT:** applies both time cutoffs and revision selection. Use for decision-time research.
- **Snapshot:** reads one explicitly pinned dataset revision. It is reproducible but is not automatically a strict historical availability query.
- **Research convenience:** may read a selected immutable revision without PIT guarantees; it must never be described as strict PIT.

## Public interfaces

- `RawStore`: immutable source-byte persistence and verified reads.
- `ParquetStore`: canonical partition write/read and integrity checks.
- `DatasetCatalog`: manifest-backed discovery, revision listing and manifest retrieval.
- `RevisionInputs` / `create_revision_id`: deterministic content-aware revision identity.
- `PointInTimeSelector`: strict two-cutoff candidate filtering and deterministic revision selection.
- `MarketDataQueryService`: pinned snapshot and strict PIT query facade.
- `QuarantineStore`: immutable quality quarantine batches.

## Required validation

CI must pass on Python 3.11, 3.12 and 3.13 with the full test suite, Ruff lint, Ruff format and strict mypy. Storage tests must cover raw and Parquet immutability, checksum/schema/row-count verification, round trips, catalog consistency, revision identity, both PIT cutoffs, future-revision exclusion, unknown availability exclusion and retraction behavior.

## Known implementation follow-up

The catalog, query and PIT primitives are being integrated and validated against the complete Stage 3.4 acceptance suite. Do not treat this document or the presence of these interfaces as a release acceptance claim until the end-to-end Stage 3 test matrix passes.
