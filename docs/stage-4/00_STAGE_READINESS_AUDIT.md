# Stage 4 — Readiness Audit

**Status:** READY_WITH_DOCUMENTED_CONTRACT_EVOLUTION  
**Target repository:** `caelonyxx/tradingbotv2`  
**Scope:** Deterministic Event and Computation Engine, chunks 4.1–4.5  
**Protected repository:** `gedon111/python-backtest-bot-research-purposes` — read-only.

## 1. Preceding-stage acceptance

### Stage 1
Stage 1 is accepted with documented research-data and execution-model limitations. Its owner-confirmed point-in-time naming is authoritative:

- Record logical availability field: `as_of_ingest_ns`.
- Query snapshot cutoff: `snapshot_cutoff_ns`.
- Filter candidates by `knowledge_ts_ns <= decision_ts_ns` and `as_of_ingest_ns <= snapshot_cutoff_ns` before revision selection.
- Physical ingestion time is separate provenance.
- Event-time ordering must be deterministic; unknown timestamps must not be fabricated.

### Stage 2
Stage 2 is `PASS_WITH_DOCUMENTED_LIMITATIONS`. The accepted report is `docs/stage-2/STAGE_2_COMPLETION_REPORT.md`. The final Stage 2 CI run 52274084164 passed on Python 3.11, 3.12 and 3.13, including pytest, Ruff lint/format and mypy.

Reusable contracts include typed identifiers, `TimestampNs`, Decimal financial primitives, immutable domain dataclasses, canonical serialization, SHA-256 hashing, atomic filesystem operations, structured errors, logging and run context.

### Stage 3
Stage 3 is `PASS_WITH_DOCUMENTED_LIMITATIONS`. Its completion evidence is `docs/stage-3/STAGE_3_COMPLETION_REPORT.md`.

- 3.1 PR #6 — ingestion — merged; Python 3.11/3.12/3.13 checks passed.
- 3.2 PR #7 — quality and quarantine — merged; matrix passed.
- 3.3 PR #8 — public read-only Binance Spot adapter — merged; matrix passed.
- 3.4 PR #9 — immutable Parquet/PIT storage — merged; matrix passed.
- 3.5 PR #10 — time-versioned instrument metadata — merged; matrix passed.
- The post-3.5 `main` commit passed all three Python quality jobs.

Stage 3 public interfaces available to Stage 4 include `MarketDataQueryService`, `DatasetQuery`, `PointInTimeSelector`, immutable `DatasetManifest` and `DatasetRevisionId`, `DailyBar`, `InstrumentRegistry`, `RawStore`, `ParquetStore`, and Stage 3 provenance/quality records.

## 2. Existing code inspection

### Existing event-related contracts
- `domain.events.EventEnvelope` already exists and is immutable.
- `domain.enums.EventType` already exists and includes some future-stage values.
- `domain.identifiers.EventId` and `SourceId` already exist.
- `TimestampNs` is the authoritative integer nanosecond type.

The existing `EventEnvelope` is intentionally minimal: it currently lacks source priority, source-record ordinal, internal ingest sequence, logical availability time, barrier time, idempotency key, correlation ID and causation ID. Stage 4 evolves it as an explicit version-2 envelope; the Stage 4 registry rejects unregistered version-1 payload envelopes. Its payload is `Any` and is not validated against an event registry.

**Required Stage 4.1 action:** explicitly evolve the existing event envelope and enum in place. Do not create a competing event envelope, event identifier, timestamp or taxonomy. Preserve existing serialized enum values and the `BAR_AVAILABLE` value for compatibility. New event types must be additive; unsupported event/payload schema versions must fail explicitly.

### Time and Stage 3 availability
- `DailyBar.as_of_ingest_ns` is a compatibility property for its logical `available_at_ns` value.
- `DailyBar.physical_ingested_at_ns` is separate physical provenance.
- For completed daily bars, Stage 4 must not make the observation visible before the Stage 3 logical availability boundary. The event's exchange/bar timestamp and scheduler barrier timestamp remain separate.
- Stage 3 PIT filtering must be performed before events are created; Stage 4 must not bypass or reinterpret a pinned dataset revision.

### Serialization and persistence
- Stage 2 canonical JSON supports deterministic primitive conversion and SHA-256 hashing.
- The generic domain serializer emits schema version 1 but does not provide typed reconstruction.
- Atomic filesystem writes and Stage 3 immutable storage primitives are available.
- Stage 4 replay/checkpoint code must therefore define explicit typed, versioned snapshot and reconstruction schemas; generic dataclass serialization alone is not a restore contract.

### Numerical foundation
- NumPy is already a runtime dependency.
- Hypothesis is already a development dependency.
- SciPy is not currently declared in `pyproject.toml`. This does not block 4.1–4.3. Before implementing any required 4.4/4.5 SciPy-backed calculations, add a bounded, locked SciPy dependency and verify all supported Python versions. Do not add Numba without a measured bottleneck and parity tests.

## 3. Stage 4 implementation boundaries

| Chunk | Responsibility | Dependency / boundary |
|---|---|---|
| 4.1 | Event schemas, explicit registry, synchronous event bus, handler contracts, idempotency | Reuse and evolve Stage 2 event envelope/types |
| 4.2 | Canonical ordering, queue, simulation clock, barriers, timers and watermark policy | Consume the 4.1 envelope; no wall-clock ordering |
| 4.3 | Append-only journal, replay, versioned checkpoints and recovery | Explicit state serializers; Stage 3 dataset/config/code identity pinned |
| 4.4 | Ring buffer and stateful numerical operators | NumPy; add SciPy only where required by specification |
| 4.5 | Independent references, tolerances, differential/adversarial and restart parity | Never use the implementation under test as its own reference |

Strategy logic, feature/alpha strategy construction, portfolio allocation/accounting, OMS, execution simulation, live connectivity and Stage 5 remain outside this stage.

## 4. Ordering and availability contract

The Stage 4 specification gives the primary ordering tuple as:

`(barrier_ts, source_priority, sequence_number)`.

It permits explicit deterministic tie-breakers when the prior contract does not fully resolve ties. The source material available here does not define a more specific Stage 1 event comparator beyond deterministic event ordering. Stage 4.2 will preserve the stated primary precedence and make the remaining tie-breakers explicit:

1. barrier timestamp;
2. source priority;
3. source sequence when supplied;
4. source identifier;
5. source-record ordinal;
6. internal ingestion sequence;
7. deterministic derived-event ordinal.

Missing source sequence numbers remain missing; no venue sequence is invented. Source row ordinal and ingestion sequence are never treated as exchange sequence numbers. Same-key conflicting envelopes fail rather than depend on insertion or operating-system order.

For completed Stage 3 bars, logical availability is sourced from `DailyBar.as_of_ingest_ns`. The scheduler barrier is no earlier than that availability. Physical ingestion time is operational provenance only and is never substituted for logical availability. Unknown source receive timestamps remain `None`.

## 5. Known constraints and non-blocking limitations

1. Stage 3 initially supports daily OHLCV observations. Trade/book event producers are not available; those taxonomy entries are reserved and must not be populated with fabricated events.
2. Historical event processing is offline and serial. No asynchronous state mutation, live feed, live order operation or hidden wall-clock dependency is permitted.
3. The existing EventEnvelope and EventType need additive schema evolution in 4.1; this is not a reason to duplicate them.
4. Typed checkpoint reconstruction is not supplied by Stage 2 and must be implemented explicitly in 4.3.
5. SciPy is absent from the current dependency set; add it only before a chunk that actually needs it.
6. The original Stage 1 documents remain in the project Library. Repository summaries and owner-approved contracts are used without claiming they replace the originals.

## 6. Readiness decision

**READY_WITH_DOCUMENTED_CONTRACT_EVOLUTION.**

Stages 1–3 are accepted with documented limitations and their required CI matrices passed. No mandatory Stage 4.1 dependency is missing. Proceed sequentially with chunk 4.1, evolving existing event domain contracts in place. Any later chunk blocked by a missing mandatory interface must document the dependency and stop only that dependent chunk.


## 7. Implementation status update — 2026-12-28

The readiness audit above records the pre-implementation decision. Subsequent implementation evidence is:

- **4.1:** merged into the repository's Stage 4 integration line; event schema and synchronous bus are implemented.
- **4.2:** deterministic scheduler implementation is complete and the Python 3.11, 3.12 and 3.13 quality matrix passed on its current branch head.
- **4.3:** PASS_WITH_DOCUMENTED_LIMITATIONS. The append-only journal, replay manifest/coordinator, explicit typed snapshots, atomic checkpoint bundle, compatibility policy and recovery selection are integrated in PR #14. The final Python 3.11/3.12/3.13 matrix passed: 460 full-suite tests per version, 136 replay/checkpoint tests per version, 97.74% replay/checkpoint coverage, Ruff lint/format and strict mypy. Evidence: `docs/stage-4/STAGE_4_3_COMPLETION_REPORT.md`.
- **4.4:** PASS_WITH_DOCUMENTED_LIMITATIONS. Stateful count-based numerical operators, typed hash-verified snapshots and the dedicated 95% computation coverage gate are complete in PR #15. Final Python 3.11/3.12/3.13 matrix passed; 545 full-suite tests per version, 85 computation tests and 99% computation coverage. Evidence: `docs/stage-4/STAGE_4_4_COMPLETION_REPORT.md`.
- **4.5:** PASS. Independent batch/recurrence references, adversarial windows, future-event perturbation, checkpoint/restart parity and Stage 3 immutable Parquet/PIT integration are complete in PR #16. Final Python 3.11/3.12/3.13 matrix passed; 556 full-suite tests per version, 93 computation tests and 99% computation coverage. Evidence: `docs/stage-4/STAGE_4_5_PARITY_REPORT.md`.

Stage 4 implementation and acceptance are complete with documented limitations. PR #15 is ready for review against `main`; PR #16 is ready for review against the 4.4 branch and depends on PR #15. Neither PR is represented as merged.

The 4.1 envelope was subsequently evolved from version 2 to version 3 by Stage 4.2 to add deterministic `derived_event_ordinal`; Stage 4.3 persists that current typed envelope and scheduler snapshot explicitly. The historical readiness statements above should be read as the pre-implementation baseline, not as a description of the current schema.
