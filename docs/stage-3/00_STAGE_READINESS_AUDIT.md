# Stage 3 — Stage Readiness Audit

**Final audit status:** PASS_WITH_DOCUMENTED_LIMITATIONS — Stage 3.1–3.5 are merged and validated; Stage 4 may proceed.
**Scope:** Final acceptance audit for Stage 3 Market Data Infrastructure, chunks 3.1–3.5.
**Target repository:** caelonyxx/tradingbotv2.
**Protected repository:** gedon111/python-backtest-bot-research-purposes — read-only; do not modify.

## 1. Authoritative Stage 1 material

The following Stage 1 artifacts were located and reviewed through the project Library and prior Stage 1 handoff:

- MASTER_PLAN.md.
- ARCHITECTURE.md.
- DECISIONS.md.
- Product scope.
- Quantitative specification.
- Architecture contracts and decisions.
- System invariants.
- Failure semantics.
- Traceability matrix.
- Stage 1 completion report.

The original source artifacts remain in the project Library and are not mirrored as complete files in this repository. Repository-local operational summaries are now present in root MASTER_PLAN.md, ARCHITECTURE.md and DECISIONS.md. Preserve the Library source references; do not silently reconstruct missing source text.

### Stage 1 contracts relevant to Stage 3

1. Initial market is Binance Spot with explicitly configured crypto spot pairs and UTC daily bars.
2. Market-data source provenance and dataset revisions are immutable.
3. Point-in-time filtering occurs before revision selection.
4. knowledge_ts_ns is distinct from as_of_ingest_ns.
5. The record field is as_of_ingest_ns; the immutable query cutoff is snapshot_cutoff_ns.
6. Candidate filtering requires knowledge_ts_ns <= decision_ts_ns and as_of_ingest_ns <= snapshot_cutoff_ns before selecting the applicable revision.
7. Missing bars are not forward-filled or fabricated by default.
8. Missing instrument identity, listing bounds or trading eligibility must not be replaced by ASSUMED_STATIC.
9. Historical corrections are distinct source revisions; no previously verified revision is overwritten.
10. Data quality failures and missing coverage must remain observable and auditable.

The owner explicitly confirmed the corrected ADR-015 naming and filter-before-revision-selection rule on 2026-12-28. See DECISIONS.md.

## 2. Stage 2 implementation inspection

### Readiness gate

- Stage 2.1 package foundation: passed and merged.
- Stage 2.2 typed configuration: passed and merged.
- Stage 2.3 domain models: passed and merged.
- Stage 2.4 infrastructure utilities: passed and merged.
- Stage 2.5 cross-module validation: PASS; final CI run 52274084164 passed on Python 3.11, 3.12 and 3.13 with 83 tests, Ruff lint/format and mypy.

Stage 2.5 now has an accepted PASS result. The final integration run is recorded above; no queued or skipped job was counted as a pass.

### Existing reusable contracts

| Area | Existing Stage 2 implementation | Stage 3 reuse |
|---|---|---|
| Configuration | Pydantic v2 immutable models, safe YAML loader, validation and config hashes | Source/universe/date-range/quality/storage configuration |
| Identifiers | VenueId, InstrumentId, DatasetId, DatasetRevisionId, SourceId and typed run/experiment identifiers | Reuse; do not duplicate |
| Time | TimestampNs, integer epoch nanoseconds, UTC conversion bridge | Reuse for every source, availability and valid-time field |
| Financial values | Decimal, Money, Currency, BasisPoints and integer tick/lot primitives | Reuse; no float parsing intermediates |
| Instruments | InstrumentIdentity, InstrumentConstraints, InstrumentMetadataRecord | Extend by explicit schema evolution |
| Market data | DailyBar and MarketDataInterval | Extend DailyBar; do not create a competing Bar model |
| Experiment provenance | ExperimentManifest and canonical config/research hashes | Reference dataset revision, code and configuration identities |
| Serialization | Versioned canonical domain JSON | Reuse and extend with schema versioning |
| Infrastructure | Clock, atomic writes, PathManager, structured logging, RunContext, software metadata and SHA-256 hashing | Reuse for ingestion, persistence and manifests |

### Schema gaps requiring explicit evolution

The existing Stage 2 models are a foundation, not a complete Stage 3 storage schema.

**DailyBar currently contains** bar start/end, available_at_ns, source identity/row, revision identity, OHLC, base volume, quote volume and trade count. Stage 3 must explicitly evolve it to represent:

- as_of_ingest_ns as the record's logical ingestion-availability timestamp. Do not keep available_at_ns as a second competing stored field; if compatibility is required, use a documented deprecated property/adapter.
- physical_ingested_at_ns separately from logical availability.
- source_published_at_ns where the source provides it.
- availability-basis classification (source, modelled or unknown).
- taker-buy base and quote volumes when present.
- source-file checksum/provenance and any additional source lineage needed by the manifest.
- explicit schema version and backward-compatibility behavior.

Raw original timestamp text/value and source timestamp unit belong in the ingestion/provenance candidate contract where necessary; they must not be lost during normalization.

**InstrumentMetadataRecord currently contains** instrument identity, valid-time bounds, as_of_ingest_ns, revision identity, source identity, constraints and status. Stage 3 must explicitly evolve it for physical ingestion timestamp, response/source hash, metadata schema version, source filters and preserved unknown source fields where required.

**MarketDataInterval currently provides the initial daily interval.** Stage 3 may implement only the explicitly required 1d profile. Do not pretend monthly intervals are fixed durations; future calendar intervals require calendar-boundary semantics.

Any schema change must bump the relevant schema version, document compatibility and include serialization/migration tests. Do not invent replacement domain types.

## 3. Stage 2 limitations and compatibility treatment

1. TimestampNs is authoritative. Python datetime conversion is microsecond precision only; never round a nanosecond source timestamp through datetime or float.
2. The configuration and domain Environment enums are separate by design. Convert explicitly at subsystem boundaries.
3. Runtime and development dependencies are locked in uv.lock. PEP 517 build-backend requirements remain separately bounded in pyproject.toml.
4. Stage 2 has no Parquet/Arrow storage, source adapters, PIT repository or instrument registry implementation. Those are Stage 3 deliverables, not hidden capabilities.
5. The original Stage 1 files are not repository-local. Preserve their Library provenance and avoid claiming the operational summaries replace the originals.

These limitations do not justify bypassing Stage 1 data or PIT contracts.

## 4. Stage 3 dependency map

- 3.1 ingestion depends on Stage 2 identifiers, TimestampNs, Decimal, DailyBar and infrastructure hashing/path/atomic-write services.
- 3.2 quality depends on canonical domain models and must separate parse success from quality acceptance; quarantine must preserve original source references.
- 3.3 Binance adapter depends on declared ingestion profiles and must be read-only. Verify current official REST, Public Data archive and checksum documentation before implementation. Public historical retrieval only; no keys or private endpoints.
- 3.4 storage depends on canonical records, schema evolution, immutable revisions, manifests and the approved PIT filter ordering.
- 3.5 instrument metadata registry depends on InstrumentMetadataRecord and explicit valid-time/ingest-time separation.

## 5. Stage 4 downstream compatibility

Stage 4 must consume Stage 3 validated data and availability semantics. Its event-envelope available_at_ns is an event-level scheduling field derived from the Stage 3 record's as_of_ingest_ns according to the configured historical availability policy; it must not be substituted with physical ingestion time.

Stage 4 must preserve the Stage 1 event ordering and tie-break contract, future-event isolation, single-owner state mutation, idempotency, immutable journal and restart-equivalence requirements. Stage 3 must not implement the event scheduler or replay engine.

## 6. Implementation gate

Before any Stage 3 code is added:

- [x] Stage 2.5 final CI matrix passes on Python 3.11, 3.12 and 3.13.
- [x] Stage 2 completion report is updated to PASS_WITH_DOCUMENTED_LIMITATIONS.
- [x] Existing DailyBar and InstrumentMetadataRecord schema evolution is documented; the schema-version bump and compatibility tests are mandatory first implementation work in the owning Stage 3 chunks.
- [x] Binance official documentation was checked on 2026-12-28; exact upstream commit references and verified endpoint/archive contracts are recorded in DECISIONS.md D-010.
- [x] Source universe and historical date range remain explicit caller/configuration inputs; no all-symbol default is implied.

## 7. Final Stage 3 acceptance

- PR #6 (3.1 ingestion), #7 (3.2 quality), #8 (3.3 Binance Spot adapter), #9 (3.4 immutable Parquet/PIT) and #10 (3.5 instrument metadata registry) are merged into main.
- Each merge commit passed the Python 3.11, 3.12 and 3.13 quality matrix, including tests, Ruff lint, Ruff format and mypy.
- The post-Stage-3.5 main commit passed the complete configured matrix.
- Stage 3.5 adds immutable, retrieval-time-addressed instrument metadata revisions, explicit source-field preservation, collision protection, symbol-change handling and evidence-backed validity closure. Unknown historical listing/delisting and constraints remain unknown rather than fabricated.
- The Stage 3 completion report records the exact merge SHAs, interfaces and remaining limitations.

**Final decision:** Stage 3 is accepted as PASS_WITH_DOCUMENTED_LIMITATIONS. Stage 4 may proceed using the documented Stage 3 data, provenance, availability, PIT and instrument-registry contracts. The original Stage 1 source artifacts remain in the project Library and have not been copied as complete files into this repository; do not claim otherwise.
