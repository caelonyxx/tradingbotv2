# Stage 4 — Readiness Audit

**Decision:** READY_WITH_DOCUMENTED_LIMITATIONS — Stage 1, Stage 2 and Stage 3 acceptance gates are satisfied. Stage 4 implementation may proceed in chunks 4.1–4.5.
**Target repository:** caelonyxx/tradingbotv2.
**Protected repositories:** gedon111/python-backtest-bot-research-purposes and newolimapo89-blip/dont-mind. Both remain untouched and read-only.
**Scope:** Deterministic event and computation engine only. Do not begin Stage 5.

## 1. Authoritative inputs reviewed

### Stage 1 source artifacts

The original Stage 1 materials were located in the project Library and reviewed through the handoff and source searches:

- MASTER_PLAN.md, ARCHITECTURE.md and DECISIONS.md.
- Product scope and quantitative specification.
- Architecture contracts and decisions.
- System invariants and failure semantics.
- Traceability matrix and Stage 1 completion report.

The original files remain in the project Library. They are not available as raw files for repository mirroring in this audit, so this repository preserves operational summaries and exact source references rather than reconstructing full documents. This is a documented provenance limitation, not permission to invent missing source text.

### Stage 2 repository artifacts

- docs/stage-2/STAGE_2_COMPLETION_REPORT.md — PASS_WITH_DOCUMENTED_LIMITATIONS.
- MASTER_PLAN.md, ARCHITECTURE.md and DECISIONS.md.
- Stage 2 package, config, domain, infrastructure and cross-module validation modules.
- pyproject.toml and uv.lock.

### Stage 3 repository artifacts

- docs/stage-3/00_STAGE_READINESS_AUDIT.md.
- docs/stage-3/STAGE_3_COMPLETION_REPORT.md.
- docs/stage-3/01_INGESTION.md through docs/stage-3/05_INSTRUMENT_METADATA_REGISTRY.md.
- Stage 3 ingestion, quality, Binance Spot, Parquet/PIT and instrument registry code and tests.
- The merged main branch and the CI evidence recorded in the Stage 3 completion report.

## 2. Stage 1 acceptance and invariants

**Stage 1 status:** PASS_WITH_DOCUMENTED_LIMITATIONS.

Stage 4 must preserve these contracts:

1. Initial market is explicitly configured Binance Spot crypto pairs; initial interval is UTC daily bars.
2. All authoritative timestamps use integer epoch nanoseconds. Python datetime conversion is microsecond precision only and must not round nanosecond source times.
3. Source/exchange time, receive time, physical ingestion time, logical availability, decision time and simulation barrier are distinct domains. Unknown timestamps remain absent and explicitly marked UNAVAILABLE.
4. Stage 3 record availability is governed by its point-in-time contract. Event available_at_ns is derived from Stage 3 logical availability under the configured historical availability policy; physical_ingested_at_ns must never replace it.
5. The canonical event ordering key is K = (barrier_ts_ns, source_priority, source_sequence, ingest_sequence).
6. source_priority = phase * 1000 + source_rank, with source_rank in [0, 999].
7. Historical daily bars use source_sequence = -1 when no source sequence exists. Do not invent a source sequence.
8. Input ingest_sequence values are assigned only after deterministic sorting by barrier, priority, source sequence and stable source-record tie-break fields. Derived events receive the next ingest sequence in deterministic emission order.
9. Event identity is the SHA-256 identity of (run_id, K, event_type, instrument_id). Persistent identity must not use Python's built-in hash.
10. One authoritative state owner applies transitions. Handlers may propose transitions but must not mutate shared state or perform uncontrolled side effects.
11. Duplicate delivery is idempotent; reusing an identity with changed content is an integrity conflict.
12. Future-event perturbation must not change earlier decisions or state. Replay from the same immutable inputs/configuration/code must produce the same event order and state digest.
13. Missing observations, unknown historical metadata and unproven availability must not be silently filled, fabricated or backdated.
14. Sells-before-buys and the Stage 1 phase/priority ordering remain deterministic where those event classes are eventually introduced.

## 3. Stage 1 documented limitations carried forward

The Stage 1 completion report records PASS_WITH_DOCUMENTED_LIMITATIONS. Relevant limitations remain:

- Historical listing/delisting dates and historical trading constraints are unavailable unless supported by source evidence. Stage 3.5 preserves unknown values and permits only evidence-backed validity closure.
- Publication latency is assumed zero where source publication evidence is absent; this assumption must remain explicit and configurable, not silently presented as observed fact.
- Backfilled historical data can contain corrections that the source archive does not expose as separately versioned revisions.
- Fee schedules, cost assumptions and execution details remain simplified or illustrative; Stage 4 must not turn these into live or authoritative execution behavior.
- The initially selected example universe may contain hindsight-selection bias; Stage 4 must not broaden it or imply an unbiased universe.
- Original Stage 1 source files remain Library-backed and are not mirrored in full here.
- The legacy source and dashboard inspection limitations remain outside Stage 4 scope.

These limitations do not block the deterministic engine, provided every input retains its availability basis, source revision and uncertainty.

## 4. Stage 2 acceptance and reusable contracts

**Stage 2 status:** PASS_WITH_DOCUMENTED_LIMITATIONS. The final Stage 2 quality matrix passed on Python 3.11, 3.12 and 3.13.

Reuse, do not duplicate:

- src-layout package, version source and Python 3.11–3.13 support.
- Strict immutable Pydantic configuration models, YAML parsing and canonical config/research hashes.
- Typed identifiers including RunId, EventId, SourceId, InstrumentId, DatasetId and DatasetRevisionId.
- TimestampNs and Decimal financial primitives.
- Domain enums, experiment manifests, DailyBar and InstrumentMetadataRecord.
- Versioned canonical JSON serialization.
- SHA-256 hashing, Clock, PathManager, atomic file writes, RunContext, structured logging and exception taxonomy.
- uv.lock and the existing pytest/Ruff/mypy CI workflow.

Stage 2 limitations relevant to Stage 4:

- Stage 2 canonical serialization did not define a generic typed deserializer; Stage 4 event serialization must be explicit and registry-driven.
- PEP 517 build-backend requirements remain separately bounded in pyproject.toml.
- Python datetime interoperability is microsecond precision only.
- Configuration and domain Environment enums remain separate by architecture and require explicit boundary conversion.

## 5. Stage 3 acceptance and reusable contracts

**Stage 3 status:** PASS_WITH_DOCUMENTED_LIMITATIONS. PRs #6–#10 for chunks 3.1–3.5 are merged into main. Their merge commits and the post-Stage-3.5 main commit passed the Python 3.11, 3.12 and 3.13 quality matrix.

Stage 4 consumes these Stage 3 contracts:

- Validated canonical DailyBar records and immutable source-record references.
- Explicit source provenance, source revision, dataset revision and schema version.
- Immutable raw and Parquet storage, manifests, catalog and point-in-time query primitives.
- knowledge_ts_ns <= decision_ts_ns and as_of_ingest_ns <= snapshot_cutoff_ns filtering before revision selection.
- physical_ingested_at_ns remains separate physical provenance.
- Instrument identity, metadata revisions, explicit current eligibility and evidence-backed validity boundaries.
- Unknown availability and unknown historical metadata remain explicit; current exchangeInfo must not be backdated.

Stage 3 does not provide a scheduler, journal, checkpoint/recovery engine or stateful computation. Those are Stage 4 deliverables.

## 6. Stage 4 scope and chunk sequence

The Stage 4 specification defines five implementation chunks:

1. **4.1 Typed event schemas and synchronous event bus.** Versioned immutable envelopes, event taxonomy, typed payloads, registry, canonical serialization, stable handler ordering, causal derived events and transaction-aware idempotency.
2. **4.2 Deterministic scheduler.** Priority queue, simulation clock, replay barriers, timer service, watermark/late-event rules, sequence-gap handling and deterministic ingest sequencing.
3. **4.3 Event journal, replay and checkpoints.** Append-only hash-linked journal, corruption detection, immutable checkpoint snapshots, compatibility validation, replay and recovery.
4. **4.4 Stateful computation.** Bounded ring buffers and deterministic rolling/incremental operators with explicit warm-up, invalid-input and numerical-stability states; every operator must snapshot and restore.
5. **4.5 Numerical parity and reproducibility.** Independent reference implementations, tolerance policy, property/differential tests, future-event isolation, batch-boundary invariance, replay equivalence and performance measurements.

The Stage 4 engine is a deterministic historical research/simulation engine. This stage does not implement strategy logic, portfolio accounting, live execution, private exchange endpoints or live order submission. Future event payload types may be defined, but no downstream behavior is implied.

## 7. Dependency and tooling audit

- Python 3.11–3.13 CI matrix exists and is mandatory.
- NumPy is already a runtime dependency.
- Hypothesis, pytest-cov and coverage are already development dependencies.
- SciPy is not currently in pyproject.toml/uv.lock; add it only when Stage 4.5 reference calculations require it, with a locked version range and regenerated uv.lock.
- Numba is not required; do not introduce it unless a measured benchmark proves a justified need.
- No separate event-sourcing framework or scheduler dependency is necessary; the Stage 4 contracts can be implemented with the standard library and existing infrastructure.

## 8. Readiness risks and controls

| Risk | Control |
|---|---|
| Confusing source, receive, physical-ingest, availability and simulation time | Carry each timestamp separately with per-field ts_basis; reject invalid ordering |
| Nondeterministic event ordering | Enforce Stage 1 K tuple and deterministic pre-sequencing tie-breaks |
| Duplicate/corrected source records conflated | Separate run-specific event ID from source-revision idempotency key |
| Handler mutates shared state or has external side effects | Synchronous handlers return immutable transition proposals; one coordinator commits |
| Partial state mutation after handler failure | Dispatch/commit/abort transaction boundary and replayable journal |
| Checkpoint omits state needed for restart | Snapshot scheduler, timers, handlers, operators, idempotency and input/config/code identities |
| Numerical drift or ambiguous warm-up | Explicit operator status, bounded state, independent reference and tolerance reports |
| Future data leaks into earlier state | Availability-aware scheduling and perturbation tests |
| Historical metadata is invented | Consume Stage 3 unknown/evidence classifications without backdating |

## 9. Stage 4 implementation gate

- [x] Stage 1 completion report is PASS_WITH_DOCUMENTED_LIMITATIONS.
- [x] Stage 2 completion report is PASS_WITH_DOCUMENTED_LIMITATIONS and final CI passed.
- [x] Stage 3 completion report is PASS_WITH_DOCUMENTED_LIMITATIONS; chunks 3.1–3.5 are merged and validated.
- [x] Stage 1 event ordering, timestamp, idempotency, state ownership and replay invariants are identified.
- [x] Stage 2 identifiers, TimestampNs, Decimal, serialization and infrastructure services are identified for reuse.
- [x] Stage 3 data, PIT, availability and instrument metadata contracts are identified for reuse.
- [x] Stage 4 scope is bounded to chunks 4.1–4.5; Stage 5 is explicitly out of scope.
- [x] Existing dependencies and missing SciPy dependency are recorded; dependency addition is deferred until 4.5.
- [ ] Final Stage 4 readiness audit review against the implementation branch and CI evidence — complete before the Stage 4 release decision.

**Readiness decision:** READY_WITH_DOCUMENTED_LIMITATIONS. There are no Stage 1–3 acceptance blockers for Stage 4. Implement 4.1 first and do not begin 4.2 until 4.1's validation gates pass. Continue sequentially through 4.5; do not begin Stage 5.