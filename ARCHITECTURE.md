# Momentum Research Lab — Architecture

## 1. System shape

MRL is a Python src-layout package under src/momentum_research_lab. The architecture is layered:

- config: validated immutable configuration and configuration identity.
- domain: identifiers, timestamps, financial primitives and immutable research entities.
- infrastructure: clocks, atomic filesystem operations, structured logging, path safety, run context, software metadata, serialization wrappers and hashing.
- data: Stage 3 ingestion, quality, venue adapters, storage and metadata registry.
- engine: Stage 4 event bus, deterministic scheduling, replay/checkpoint and numerical computation.

The Stage 3 data package and Stage 4 engine package are not to be implemented inside Stage 2 modules.

## 2. Dependency direction

- Configuration is independent of domain and infrastructure.
- Domain is independent of configuration and infrastructure.
- Infrastructure may depend on domain primitives and standard-library services, but not on configuration.
- Data infrastructure may depend on config, domain and infrastructure.
- Engine may depend on validated data interfaces, domain and infrastructure.
- Strategy and portfolio logic are outside Stage 3 and Stage 4 implementation scope unless a later stage explicitly authorizes them.

Cross-layer dependencies must be expressed through stable public interfaces. No package should import another subsystem's private implementation details.

## 3. Representation contracts

- Financial prices, quantities, fees and monetary values use Decimal.
- Time and ordering fields use integer UTC epoch nanoseconds through the Stage 2 TimestampNs primitive.
- Python datetime is an interoperability type only and cannot represent the authoritative sub-microsecond timestamp.
- Identifiers use Stage 2 typed identifiers; do not introduce second RunId, InstrumentId, VenueId or DatasetId systems.
- Canonical serialization delegates to the Stage 2 domain serializer.
- Persistent hashes use SHA-256 over exact bytes or canonical serialized values.
- Dependency resolution is committed in uv.lock and CI uses locked installation.

## 4. Point-in-time and provenance contracts

Market observation event time, source knowledge time, MRL ingestion availability and physical ingestion time are distinct concepts.

The approved Stage 1 PIT naming is:

- knowledge_ts_ns: when the source information was knowable in the market/source domain.
- as_of_ingest_ns: the record's logical ingestion-availability timestamp.
- decision_ts_ns: the research decision-time cutoff.
- snapshot_cutoff_ns: the immutable ingestion-snapshot cutoff for the query.

Candidate records must be filtered by knowledge_ts_ns <= decision_ts_ns and as_of_ingest_ns <= snapshot_cutoff_ns before revision selection. The record field is as_of_ingest_ns; snapshot_cutoff_ns is a query parameter, not a record field. Physical ingestion timestamps, where captured, remain separate provenance.

No source revision may overwrite another. Corrections are new immutable revisions. Dataset manifests record source hashes, schema/parser/validator versions, dataset revision, configuration hash and code revision.

## 5. Stage 3 data pipeline

External historical data enters through source adapters and raw preservation. Generic ingestion parses declared formats, normalizes source values, and emits either candidate records or structured rejections. The quality engine classifies syntax, semantic, dataset and provenance issues. Valid observations enter canonical Stage 2 domain models through explicit schema evolution; invalid/conflicting observations remain in quarantine.

Storage uses immutable Parquet/Arrow partitions, manifests and catalog revisions. Default queries exclude quarantined and incomplete observations. Point-in-time queries must enforce the contracts in section 4. Missing intervals are reported, never fabricated or forward-filled by default.

The initial adapter is public, read-only Binance Spot historical data. No private account or trading endpoints are permitted.

## 6. Stage 4 deterministic engine

The event envelope distinguishes exchange, receive, ingestion, availability and barrier timestamps. Stable event identity, source-record identity, causality and idempotency are separate.

The scheduler orders events by the established Stage 1 ordering contract with deterministic tie-breaks. A single authoritative coordinator performs state transitions. Future events cannot affect earlier committed barriers; new events at or before a proven completeness watermark are rejected unless they are idempotent redeliveries. Processed ordering-key history is retained in versioned queue snapshots.

The event journal is append-only. Checkpoints are versioned, integrity-checked and committed only at consistent transaction boundaries. Full replay and checkpoint-resume must produce equivalent logical state.

Stateful operators expose explicit validity, warm-up, reset, update and snapshot semantics. Numerical parity is tested against independent reference implementations, with exact comparisons for discrete state and documented tolerances for floating-point outputs.

## 7. Failure and side-effect rules

- No silent event loss, data loss, timestamp substitution, numerical substitution or partial state commit.
- No uncontrolled asynchronous state mutation.
- No import-time filesystem creation, network access, logging configuration or generated run identity.
- File writes use explicit atomic operations.
- Logging context and error context redact sensitive fields.
- Failures carry stable codes and structured context; recoverability is explicit.
- Invalid checkpoints, corrupted journal segments, incompatible schema versions and unresolved data conflicts fail safely.

## 8. Current implementation boundary

Stage 2 provides the foundational package/config/domain/infrastructure contracts. Stage 3 owns market-data infrastructure. Stage 4 owns deterministic event and computation infrastructure. Neither Stage 3 nor Stage 4 may implement live trading.


## Stage 4.2 — Deterministic scheduler

The Stage 4.2 scheduler builds on the Stage 4.1 canonical event envelope and registry. It provides a registry-validated bounded heap queue, explicit monotonic simulation clock, processing barriers gated by source/dataset completeness, simulation-time timers, sequence and clock-skew anomaly monitors, and a serial scheduler coordinator. Queue and scheduler snapshots are typed in-memory structures; durable journal/checkpoint persistence remains Stage 4.3.


## Stage 4.3 — Journal, replay and checkpoint persistence

The replay subsystem persists accepted event history in a single-writer local JSONL journal. Every record has a monotonic sequence, typed envelope, lifecycle status, semantic content digest and SHA-256 linkage to the previous record. Append operations fsync before success; complete-chain verification is mandatory before replay or recovery. A trailing partial line is a hard failure unless explicitly truncated through the documented repair operation.

Replay uses the Stage 4.2 scheduler as the only ordering authority. Accepted root inputs and timer-schedule commands are journaled; derived events are regenerated deterministically by their handlers and timer manager. Replay manifests pin dataset revisions, journal identity, ordering policy, configuration hash, software/code revisions, numerical-library versions, scheduler version and operator-version registry.

Checkpoint bundles use explicit typed JSON state snapshots, a versioned manifest, checksums and an immutable COMMITTED marker. Publication uses Stage 3's AtomicFileWriter. Recovery validates the entire journal, snapshot checksum, schema and experiment compatibility before selecting the newest valid checkpoint. Queue contents, processed ordering keys, idempotency ledger, timers, watermarks and clock state are restored together.

The replay callback and the local journal cannot share an arbitrary external state-store transaction. The callback must therefore be atomic and idempotent by event identity; after a crash between state commit and durable journal COMMITTED status, the callback may be retried. The engine does not claim cross-store exactly-once delivery.


## 9. Stage 5 quantitative research and alpha engine

Stage 5 consumes completed, validated Stage 3 DailyBar observations through the Stage 4 BAR_CLOSE event stream and strict PIT query service. It extends the canonical domain rather than introducing a second OHLCV model or data loader.

The Stage 5 feature framework is an explicit versioned registry with typed metadata/parameters, deterministic dependency graph, immutable execution context, validity-aware result schema, causal lineage, content-addressed cache and operator-composed snapshots. Feature state is isolated by feature/version/parameter/instrument/dataset revision. Consecutive daily features reset on gaps and on missing required canonical fields. Stage 5 feature events use typed FEATURE_UPDATED and FEATURE_INVALIDATED payloads through a Stage 5 event-registry extension; the Stage 4 default event schema remains unchanged.

The 28-period momentum strategy is a separate feature-driven strategy layer. It consumes the registered 28-day close-return feature, emits immutable LONG/FLAT decisions after the completed close, and records next-daily-open eligibility. The multi-instrument coordinator resolves explicit USDT-quoted Binance Spot membership using Stage 3 point-in-time metadata, applies an explicit completeness policy and emits immutable equal-weight target proposals. It does not create orders, fills, holdings or accounting state.

Stage 5 is research-only. Portfolio accounting, order sizing, execution simulation, transaction costs and live connectivity remain outside its boundary and are not implemented before Stage 6 authorization. Mathematical correctness and reproducibility do not imply predictive profitability.


## Stage 5.4 — Multi-instrument proposal boundary

Stage 5.4 adds a point-in-time configured universe adapter and a pure, deterministic strategy-evaluation/proposal path under strategies/. Each instrument is evaluated independently from its own immutable Stage 5 context. Stage 1's accepted invalid-instrument policy, owner-approved in ADR D-042, is explicit: invalid or ineligible instruments receive zero target weight and do not enter the valid-LONG allocation denominator. Structural proposal inconsistencies fail closed. Target proposals are research outputs only; they are not holdings, accounting entries or executable orders. Stage 6 remains separate.
