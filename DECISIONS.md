# Momentum Research Lab — Decision Log

This repository decision log records implementation decisions and owner-confirmed clarifications. The original Stage 1 ADR source documents remain in the user's project Library and should be mirrored into docs/stage-1 before Stage 3's final documentation freeze.

## D-001 — Python and package layout

Use Python 3.11–3.13 and a src-layout package. Keep one authoritative package version. Validate the supported interpreter matrix in CI.

## D-002 — Dependency management

Use uv 0.10.0 for dependency resolution and commit uv.lock. CI uses uv sync --locked. Compatibility ranges remain in pyproject.toml; the lock captures the resolved project runtime and development graph. Build-system requirements remain separately bounded in pyproject.toml.

## D-003 — Financial and timestamp representations

Use Decimal for financial values and integer UTC epoch nanoseconds through TimestampNs for authoritative time. Python datetime conversion is limited to microsecond precision and must not replace the integer representation.

## D-004 — Configuration boundary

Use immutable Pydantic v2 configuration models and safe YAML loading with duplicate-key rejection. Configuration is independent of domain and infrastructure. Environment overrides are explicit and allowlisted.

## D-005 — Canonical serialization and hashing

Use the Stage 2 domain serializer as the canonical representation. Infrastructure serialization delegates to it. Use SHA-256 for persistent content and canonical-value digests; never use Python's built-in hash for persistent identity.

## D-006 — Infrastructure side effects

Filesystem creation, atomic writes, logging configuration, metadata collection and run-context creation are explicit operations. Importing a package or module must not perform them.

## ADR-015 — Point-in-time record availability naming (owner-confirmed)

The record field is as_of_ingest_ns. The immutable ingestion query cutoff is snapshot_cutoff_ns. These names are not interchangeable.

For a point-in-time query, filter candidate records before revision selection using both:
1. knowledge_ts_ns <= decision_ts_ns.
2. as_of_ingest_ns <= snapshot_cutoff_ns.

Only after these filters may the query select the applicable source revision using the established deterministic revision/tie-break contract. Physical ingestion time, if captured, is separate provenance and is not substituted for logical availability.

**Owner confirmation:** The corrected naming and filter-before-revision-selection rule were explicitly approved on 2026-12-28.

## D-007 — Stage 3 source boundary

Stage 3 initial retrieval is public, read-only Binance Spot historical data. No private endpoints, credentials, live feeds, futures, options, margin, perpetual contracts or trading operations.

## D-008 — Stage 4 state-transition authority

Stage 4 uses one authoritative synchronous coordinator for state mutation. Event order and barrier semantics are deterministic. No uncontrolled asynchronous consumers or parallel state mutation.

## D-009 — Scope separation

Stage 3 owns ingestion, data quality, source adapters, immutable dataset storage and time-versioned instrument metadata. Stage 4 owns typed events, deterministic scheduling, replay/checkpoints, stateful computation and numerical parity. Strategy, portfolio optimization, OMS and live execution remain excluded unless separately authorized.


## D-010 — Binance Spot public historical source contract (verified 2026-12-28)

Official Binance repositories and current terms were inspected before implementing the Stage 3.3 adapter. Repository HEAD commits at verification time:

- `binance/binance-spot-api-docs`: `0bdd70b9b4dc52631819a1cb57be5949602e0770` (2026-12-23).
  - `rest-api.md` blob: `d5b6f12700648889535c0908d1239244ea5b7a9a`.
  - `faqs/market_data_only.md` blob: `b76644e5e34dc800d148f133620ed5798333163d`.
- `binance/binance-public-data`: `65789b9bdaf74e065f9db6540296b148be0eac0a` (2026-12-21).
  - `python/download-kline.py` blob: `1be67917f7e8b27d60f2ce3d58493cd927601a90`.
  - `python/utility.py` blob: `588e459db1258a12d8dcc3aaa4921014bea752c9`.
  - `TERMS_AND_CONDITIONS.md` blob: `7c096b212bb100f5a57e9ff3020ad40e560293e1`.

Verified REST contracts:

1. The Spot kline endpoint is `GET /api/v3/klines`. `symbol` and `interval` are required; `startTime`, `endTime`, and `timeZone` are optional. The documented default limit is 500, maximum is 1000, endpoint weight is 2, and data source is Database.
2. Klines are uniquely identified by open time. The response contains 12 positional fields: open time, OHLC, base volume, close time, quote volume, trade count, taker-buy base volume, taker-buy quote volume, and Ignore.
3. Public market-data REST calls use `https://data-api.binance.vision`; the Market Data Only FAQ states these endpoints do not require authentication or an API key.
4. Response timestamps default to milliseconds. The `X-MBX-TIME-UNIT:MICROSECOND` header requests microsecond response timestamps; timestamp parameters accept milliseconds or microseconds. The adapter uses the header and an explicit microsecond profile, never magnitude guessing.
5. REST data is returned chronologically. Requests use UTC `timeZone=0`, bounded pages, and non-overlapping pagination. The current incomplete daily candle is excluded.
6. HTTP 429 requires backoff; repeated rate-limit violations can produce HTTP 418 IP bans. `Retry-After` supplies the required wait in seconds. The client monitors `X-MBX-USED-WEIGHT-*` headers and enforces a configurable safety margin against `REQUEST_WEIGHT` limits learned from `exchangeInfo`. It does not retry arbitrary 4xx responses.

Verified archive contracts:

1. Spot archive URLs use `https://data.binance.vision/data/spot/{daily|monthly}/klines/{SYMBOL}/{INTERVAL}/`.
2. Daily filenames are `SYMBOL-INTERVAL-YYYY-MM-DD.zip`; monthly filenames are `SYMBOL-INTERVAL-YYYY-MM.zip`. The official downloader confirms these paths and filename formats.
3. Spot archive timestamps from 2025-01-01 onward are microseconds; earlier Spot archive timestamps use milliseconds. Archive manifests record the selected ingestion profile.
4. Each ZIP has a sibling `.CHECKSUM` file. Verify SHA-256 against the exact downloaded ZIP bytes before extraction. Missing checksum means `UNVERIFIED`, not `VERIFIED`.
5. Binance states archived files may later be updated to correct issues. Store each verified revision by digest and never overwrite an earlier archive revision. Missing archive dates are reported; no synthetic data is created.
6. The adapter supports only explicit Spot `1d` requests in this chunk. It does not enumerate every symbol, download Futures/Options data, or infer historical listing status from current `exchangeInfo`.

## D-011 — Binance data licensing and permitted research scope (verified 2026-12-28)

The two public-source routes are governed by separate documents and must not be conflated:

- Historical archives from `data.binance.vision`: Binance Vision Dataset Terms v1.1, last updated 2026-12-21, under CC BY-NC-SA 4.0 plus supplemental terms.
- Public REST data from the Binance Developer API: Binance API Market Data Terms v1.0, last updated 2026-12-04, under CC BY-NC-SA 4.0 plus supplemental terms.

The terms expressly permit non-commercial research and algorithmic historical backtesting for purely personal, non-production research. The Vision Dataset Terms additionally state a limited personal-trading permission using only the user's own funds and for the user's own benefit. That permission does not authorize client/third-party trading, selling signals or analytics, commercial customer-facing software, or redistribution/hosting of datasets. The API Market Data Terms do not contain that same personal-trading exception and prohibit commercial use, third-party live trading, automated commercial order generation, and redistribution/hosting.

Implementation boundary:

- This repository remains a non-production research and backtesting system. The Binance adapter is read-only and exposes no private endpoints, credentials, order methods, or execution operations.
- Do not distribute Binance source datasets or derivative raw feeds from this repository. Preserve required attribution and applicable CC BY-NC-SA 4.0 obligations for any permitted redistributed derivative work.
- Any future commercial product, customer-facing service, third-party strategy operation, or use outside the stated non-commercial research scope is blocked pending a separate written Binance enterprise data licence and legal review.
- This engineering decision is not legal advice. Re-check the live terms before each new source integration or any scope change.

Source documents:
- Binance Vision Dataset Terms v1.1: https://github.com/binance/binance-public-data/blob/master/TERMS_AND_CONDITIONS.md
- Binance Vision Dataset FAQ (2026-12-21): https://github.com/binance/binance-public-data/blob/master/FAQ.md
- Binance API Market Data Terms v1.0 (2026-12-04): https://bin.bnbstatic.com/static/cms/cg08ou2ak0tn7mcplvfg/file/357e770240217327e18cb0709bffb5012253c00efaa7b52eb96add4d2fdb99c9.pdf


## D-012 — Canonical event envelope evolution

Stage 4 evolves the existing `domain.events.EventEnvelope` and `domain.enums.EventType` in place. Existing serialized event values remain valid. The envelope keeps exchange, receive, internal ingestion, logical availability and scheduler barrier timestamps distinct. Stage 3's `DailyBar.as_of_ingest_ns` is the logical availability source; `physical_ingested_at_ns` is not substituted. Event payloads are validated through an explicitly constructed registry. This avoids a competing event model and import-side-effect registration.

## D-013 — Transaction-aware synchronous event dispatch

The authoritative event bus is synchronous and serial. Handlers return transition proposals and derived events; they do not commit shared state or perform external side effects. Handler order is ascending integer priority, then stable handler ID. The coordinator commits all proposals transactionally and only then acknowledges the event in the idempotency ledger. Failed transactions abort the reservation so replay can retry. Pending dispatches are not serialized as committed idempotency state.

## D-014 — Deterministic event identity and causal lineage

Market-data event identity is a SHA-256 digest of source, canonical instrument, interval, source-record identity and source revision. Corrected source revisions therefore produce distinct events. Derived identities include parent event, handler ID, derived ordinal and event type. A derived event must point to its parent through `causation_id` and retain the correlation root. Python's built-in `hash()` is prohibited for persistent identity.

## D-015 — Event ordering tie-break contract

The primary Stage 4 scheduler ordering tuple is `(barrier_ts_ns, source_priority, source_sequence)`. Where source sequence is absent, it remains absent. Deterministic tie-breakers follow in this order: source ID, source-record ordinal, internal ingestion sequence, and derived-event ordinal. These fields are separate domains; no source row ordinal or internal sequence is promoted to an invented exchange sequence. Conflicting events with identical complete ordering keys are rejected rather than ordered by insertion timing.


## D-016 — Event producer category validation

Each event envelope declares its producer category. The event registry binds each event type and schema version to its permitted producer category and rejects mismatches. The category is part of the semantic event digest. This prevents a valid payload from being emitted by an unapproved subsystem.

## D-017 — Idempotency content integrity

Idempotency is based on the semantic event-content digest, not only the event ID or idempotency key. The digest excludes delivery identity fields but includes event type, schema, producer, source, time/ordering metadata, causal references and typed payload. Exact redelivery is a duplicate; reusing an event ID or idempotency key with changed content is an integrity conflict.


## D-018 — Completed-bar event availability

A validated Stage 3 `DailyBar` is normalized as a `BAR_CLOSE` event. Its exchange event timestamp is the completed bar end; its logical availability and initial scheduler barrier are `DailyBar.as_of_ingest_ns`. The actual internal ingestion timestamp is supplied separately by the event factory. Unknown receive timestamps remain absent. The factory requires a pinned dataset revision and explicit source-record identity; it does not infer historical availability or fabricate BAR_OPEN, trade or order-book observations.


## D-019 — Canonical scheduler ordering and serial ownership

Stage 4.2 orders events by the established primary tuple (barrier timestamp, source priority, source sequence), ascending. Missing source sequences remain absent and sort after supplied values. Stable tie-breakers are source ID, source-record ordinal, internal ingestion sequence and derived-event ordinal. The complete key must be unique; conflicting events are rejected rather than ordered by heap insertion timing. The scheduler is a single-owner coordinator and state-transition callbacks commit before the event bus acknowledges idempotency.

## D-020 — Explicit simulation completeness, barriers and timers

Simulation time advances only from event barrier timestamps. A barrier is complete only when no eligible event remains and explicit source watermarks or a materialized-dataset completeness boundary prove coverage through the barrier. Watermarks never derive from wall-clock time. Timers are deterministic TIMER_FIRED envelopes in the same queue; recurring timer state changes only after successful firing-event commit. Late events earlier than committed simulation time or at/before a proven source/dataset completeness watermark are rejected; already-pending and already-committed duplicate deliveries remain idempotent. Historical correction requires restoring an earlier checkpoint and explicit replay/rebuild.


## D-021 — Versioned derived-event ordering metadata

Stage 4.2 adds `derived_event_ordinal` to the canonical envelope as schema version 3. The ordinal is assigned by the single-owner scheduler after deterministic handler ordering and is included in the semantic event-content digest and queue snapshot. Stage 4.1 schema version 2 remains the accepted historical baseline; the scheduler registry now emits and validates version 3. Durable migration and backward-compatible journal readers are deferred to Stage 4.3 because Stage 4.1 did not persist event journals.


## D-022 — Processed ordering-key history

The event queue retains complete ordering keys after successful processing, not merely while events are pending. A distinct event that reuses a processed complete key is rejected even if it arrives after the earlier event was popped. Processed-key history is part of the versioned queue snapshot and is restored alongside the idempotency ledger. Failed or aborted events are requeued without being marked processed.


## D-023 — Local append-only journal format and integrity chain

Use a single-writer local UTF-8 JSONL journal for the initial Stage 4.3 release. It supports append-and-fsync durability without introducing distributed infrastructure or weakening the existing immutable Parquet data store. Each journal record is canonical JSON with a monotonic sequence, typed event envelope, lifecycle status, semantic content digest, previous-record SHA-256 and record SHA-256. The whole file is verified before replay/recovery. A torn final line is an integrity failure; explicit repair may truncate only bytes after the last complete newline. Journal rotation, archival compaction and retention remain deferred until a measured need and a compatible segment manifest are specified.

**Alternatives considered:** write each event as a Parquet row; introduce Kafka or another distributed log; append unchecksummed JSON. Parquet is appropriate for immutable analytical segments but not required for the initial low-latency append boundary; distributed streaming is outside the offline single-owner mandate; unchecked JSON cannot establish integrity.

**Consequences:** simple local durability and auditable order; a single writer and one growing file are operational limits. The single-writer lock prevents concurrent appenders from interleaving records.

## D-024 — Typed checkpoint bundles and atomic commit marker

Checkpoint state uses an explicit versioned JSON decoder for known scheduler dataclasses, identifiers, timestamps, enums and registered event payloads. It never uses unrestricted pickle. A checkpoint consists of an immutable snapshot, a versioned manifest and a COMMITTED marker containing the manifest digest. The snapshot and manifest are written through Stage 3 AtomicFileWriter; the marker is published last. Recovery accepts only bundles whose marker, manifest, snapshot byte size and SHA-256 all verify.

**Alternatives considered:** pickle object graphs; generic dataclass reconstruction by dynamic imports; mutable in-place checkpoint files. These alternatives either execute untrusted deserialization, bypass schema compatibility, or expose partially written state.

**Consequences:** every new persisted subsystem state requires an explicit schema decoder and compatibility version. The current state mapping accepts canonical JSON primitives; Stage 4.4 must add concrete operator snapshots through that typed boundary.

## D-025 — Replay commit ordering and at-least-once crash semantics

The replay coordinator writes DISPATCHED before invoking the caller-owned state commit callback and writes COMMITTED only after the scheduler transaction completes. The scheduler's idempotency ledger acknowledges the event only after the callback succeeds. If a process dies after the external state commit but before the COMMITTED journal record is durable, recovery may invoke the callback again. The callback must atomically commit state and an applied-event identity marker, or otherwise be idempotent by event ID. No claim of cross-store exactly-once processing is made without a shared transaction manager.

**Alternatives considered:** mark the journal COMMITTED before state commit (risks losing state application); claim exactly-once across unrelated stores (not implementable); acknowledge scheduler idempotency before callback success (breaks retry semantics).

**Consequences:** crash recovery is retry-safe when the state owner honors the idempotency contract. A future transactional state store may provide a stronger atomic boundary.

## D-026 — Checkpoint compatibility and recovery selection

A checkpoint is compatible only when its configuration hash and ordered dataset revision references match the requested replay, and every component schema version is supported. Exact code-revision matching is configurable because some schema-compatible code updates may be safe; release/reproducibility workflows may require exact code identity. Recovery verifies journal continuity and that the checkpoint points to a matching COMMITTED journal record, then chooses the newest valid compatible checkpoint. Corrupt or incompatible candidates are rejected; full replay is an explicit fallback, never a silent downgrade.


## D-027 — Journal timer admission before scheduler mutation

Timer creation accepts a pre-commit callback after the deterministic timer event has been fully constructed but before the timer queue or timer-manager state is mutated. The replay coordinator uses this hook to durably append the ACCEPTED timer record, including recurrence metadata, before admitting the timer. If the journal append fails, no timer state is created; if queue admission fails after the journal append, the journal records FAILED and the timer remains retryable.

**Alternatives considered:** append after scheduling (crash can lose an accepted timer); append before constructing the deterministic event (journal cannot record its exact identity/order key); serialize timer creation only in periodic checkpoints (loses timers scheduled since the last checkpoint).

**Consequences:** timer admission has the same write-ahead durability boundary as external events. The callback is optional, so existing direct scheduler users retain the original behavior.


## D-028 — Explicit versioned feature registration

Stage 5 features register explicitly by `(feature_id, feature_version)`. Importing a module never mutates a registry. Every registration validates a typed parameter schema and records its canonical SHA-256 parameter hash, implementation version and independent reference identifier. Feature dependencies pin both identifier and version. The registry snapshot is canonically ordered and captures parameter, implementation, reference and metadata identity.

**Alternatives considered:** implicit registration during imports; resolving "latest" dependency versions; process-random Python hashes. These approaches make run identity dependent on import order, mutable registry state or process environment.

**Consequences:** feature catalog changes are explicit and auditable. A feature implementation or mathematical semantic change requires a version or identity change.

## D-029 — Feature state isolation and strict daily continuity

Feature state is owned by `(feature_id, feature_version, parameter_hash, instrument_id, dataset_revision_id)`. Stage 5 daily rolling features require consecutive UTC daily observation boundaries. A skipped daily interval or missing required canonical field invalidates the current output, resets the affected state and restarts warm-up; no forward-fill or synthetic observation is permitted. Stage 4 operators remain generic count-window primitives and are not redefined as calendar windows.

**Alternatives considered:** sharing state by feature name only; treating the N most recent rows as consecutive days; skipping missing observations without resetting state. These would permit cross-instrument contamination or silently bridge gaps.

**Consequences:** warm-up is restarted independently per instrument and immutable dataset revision. The first observation at a gap boundary is explicitly invalidated; subsequent contiguous observations rebuild state.

## D-030 — Causal feature lineage and content-addressed cache

Every feature result retains source dataset/revision, source event, dependency result identities, parameter/configuration identity, logical availability, processing time, implementation and numerical policy. Cache keys include feature/version, parameter hash, configuration hash, instrument, observation timestamp, dataset/revision, dependency lineage, numerical policy and implementation version. Only valid stateless results are currently short-circuited from cache; stateful features still advance their owned operator state in order.

**Alternatives considered:** caching by feature name and timestamp; caching invalid or warming-up outputs as valid; bypassing PIT validation on cache hit. These allow stale or incompatible results to leak across revisions and runs.

**Consequences:** cache hits cannot change values or bypass causality/validity checks. Revision invalidation is explicit. Stateful cache acceleration remains deferred until an operator-state digest is part of the cache identity.

## D-031 — Typed Stage 5 feature events

Stage 4's FEATURE_UPDATED and FEATURE_INVALIDATED enum values remain stable, but their default Stage 4 registry definitions use generic entity references. Stage 5 builds an explicit event-registry extension with typed feature payloads and deterministic derived-event identity, preserving parent causation and correlation. The Stage 4 default registry is not silently reinterpreted.

**Alternatives considered:** overloading generic entity references with hidden JSON fields; mutating Stage 4 payload meaning; introducing new duplicate event-type names. Typed Stage 5 payloads preserve the existing event taxonomy while making the new contract explicit.

**Consequences:** consumers of Stage 5 feature events must use the Stage 5 event registry. All derived events are validated through the existing EventEnvelope, idempotency and scheduler contracts.

## D-032 — Numerical parity comparator and tolerance profile

Stage 4.5's independent test references did not expose a general reusable public comparator. Stage 5 adds a small binary64 comparator to the Stage 4 computation package. It reports absolute error, relative error with a documented denominator floor, allowed error and equivalence. Nonfinite values always fail. The baseline relative target remains (10^{-12}), with a separate absolute tolerance near zero.

**Alternatives considered:** duplicating approximate comparisons in every feature test; relying on one global pytest approximation; raising tolerances globally. A shared explicit comparator gives consistent reports without sharing incremental operator calculations.

**Consequences:** independent feature references remain independent; only comparison policy is shared. Feature-specific tolerance exceptions require mathematical justification.

## D-033 — Defer SciPy until a locked numerical reference requires it

Stage 5's quantitative specification names NumPy and SciPy. Stage 5.1's typed registry, orchestration and comparator require only the existing NumPy/runtime and Python standard library. The SciPy dependency was briefly added, but the automated lock-refresh workflow resolved it and could not push the generated uv.lock commit. To keep every Stage 5 commit reproducible, SciPy is deferred until the first 5.3 reference that materially uses it; at that point it must be added with a regenerated committed lock and a passing Python 3.11–3.13 matrix. Do not merge an unlocked dependency.

**Consequences:** 5.1 can proceed without an unused dependency. Stage 5.3 cannot claim full completion if SciPy is required by an implemented reference but is absent from the locked environment.


## D-034 — Exact zero covariance for a constant rolling coordinate

A rolling covariance window must return exactly zero when every value in either coordinate is identical. Reversible Welford updates can accumulate small co-moment error through floating-point subtraction. The Stage 4 operator now uses its compensated two-pass recomputation on every update for windows of at most 16 observations, on the existing periodic rebase for larger windows, and whenever a larger window has an exactly constant coordinate. These are bounded mathematical recomputations, not tolerance clipping: no epsilon threshold or relaxed parity tolerance is introduced.

**Alternatives considered:** widen the reference test's absolute tolerance; clamp all small covariance values to zero; leave the negative residual. Widening/clipping could conceal real small covariance, and leaving it violates the exact constant-coordinate invariant.

**Consequences:** windows of at most 16 observations use a bounded O(window) update; larger windows retain the incremental O(1) update with periodic and exact-degeneracy rebases. Deterministic regression fixtures preserve both discovered edge cases.


## D-035 — Atomic per-event feature state transitions

A BAR_CLOSE event is applied as one feature-graph transaction. Before evaluating the graph, the orchestrator captures versioned snapshots only for the affected instrument and dataset revision, plus their per-state timestamp/event/validity ledgers. This keeps rollback work proportional to the number of registered features rather than the total number of instruments. If any feature fails, it restores the prior state map and ledgers and leaves the event uncommitted so the same event can be retried. The event result ledger is committed only after every registered feature completes. A restored state also rejects redelivery of its last processed event ID before any state update; durable derived-event idempotency remains the Stage 4 event journal's responsibility.

**Alternatives considered:** committing each feature independently; marking the event processed before all features finish; retrying after partial mutation. These approaches can leave upstream feature state advanced while downstream features are missing, or make retries impossible.

**Consequences:** stateful feature snapshots must be restorable. Valid stateless cache entries created before a later failure may remain because they are content-addressed and deterministic; they do not advance mutable state and cannot alter retry results.


## D-036 — Feature snapshot compatibility identity

A stateful feature snapshot records the feature implementation version, canonical run configuration hash and numerical-policy version in addition to the feature/version/parameter/instrument/dataset identity. Restore rejects an implementation-version mismatch. The first event after restore must match the snapshot's configuration and numerical-policy identity before state can advance.

**Alternatives considered:** trusting feature version alone; restoring state and silently continuing under a different numerical policy or run configuration.

**Consequences:** a research run cannot reuse state across incompatible implementation or numerical settings. A new run with a different configuration must start from a compatible checkpoint or rebuild warm-up state.


## D-037 — Preserve rolling covariance parity without widening tolerances

The Stage 5 readiness/integration matrix exposed an adversarial Stage 4 rolling-covariance window whose reversible online updates exceeded the existing independent two-pass reference tolerance by a very small amount. Keep the mathematical contract unchanged (sample/population covariance according to the configured `ddof`). For small windows, recompute from the bounded ring-buffer contents after each update; for larger windows, retain periodic rebasing and recompute on exact constant-coordinate boundaries so covariance remains exactly zero where mathematically required.

**Alternatives considered:** widening the global tolerance, clipping small nonzero values to zero, or duplicating covariance calculations in Stage 5.

**Consequences:** Stage 4's public numerical semantics remain unchanged; only the stability of the implementation improves. Adversarial reference tests cover the previously failing eviction and constant-coordinate cases.


## D-038 — Exact Decimal momentum direction

The 28-day momentum feature publishes its numerical return as float64 for the Stage 5 numerical contract, and also publishes a typed exact sign derived from the original Decimal closes: `-1`, `0` or `1`. The strategy maps only exact sign (+1) to LONG; zero and negative signs map to valid FLAT. It must not infer direction from a rounded float64 return.

**Reason:** Stage 1 §2 explicitly requires Decimal source-price comparison so the zero boundary is independent of floating-point rounding. This is an additive feature-result field, not a change to the momentum formula.

## D-039 — Availability-aware next-open eligibility

The reference strategy's eligible execution time is the first UTC daily open boundary greater than or equal to the logical decision availability timestamp. When availability equals the completed bar end (the Stage 1 zero-lag profile), this is the immediately following bar's open at the same instant under the Stage 1 phase-ordering rule. If a source/model availability timestamp is later, eligibility advances to the next daily boundary; the strategy never backdates a target to an open that occurred before its inputs were available.

## D-040 — Missing legacy source and parity scope

No source-code implementation of the original 28-day LONG/FLAT strategy was found in the accepted project repository or the protected legacy repository. Stage 1's completion report explicitly records LIM-01. Stage 5.2 therefore uses Stage 1 §2 as the authoritative formula/signal contract and validates it with an independent Decimal reference and golden tests. Reports must say "Stage 1 mathematical/signal parity"; they must not claim source-code legacy parity. The legacy accounting convention remains provisional and outside Stage 5.

## D-041 — Preserve Stage 1 target-weight rounding

For the baseline portfolio, target weights retain the Stage 1 §3 rule: divide equally over positive signals, then quantize each Decimal weight down to (10^{-12}) using `ROUND_DOWN`. The total may be below one; no residual is reassigned. This takes precedence over the conflicting Stage 5 §8.10 ROUND_HALF_EVEN/residual wording. No financial quantity rounding is performed in Stage 5.

## D-042 — Stage 5 completeness-policy conflict blocks 5.4

Stage 1 §3 specifies zero target weight for an invalid instrument while valid LONG instruments continue to receive equal weights. Stage 5 §8.6 instead makes any invalid eligible instrument invalidate the entire proposal by default. These policies are not equivalent. Stage 5.4 must not select or implement a default until the project owner resolves the conflict, either by accepting Stage 1 behavior as the baseline default or by explicitly amending the Stage 1 contract through an approved ADR. The alternate policy can remain an explicit research option.


## D-043 — Stateful feature availability is the maximum over its full input window

A stateful feature must report the maximum logical `available_at_ns` of every source observation in its active window, not merely the current bar's availability. `FeatureComputation` therefore carries an optional `available_at_ns`; the orchestrator verifies it is no earlier than current/dependency availability and that computation time is not earlier than the resulting maximum. Rolling features maintain availability history in their state and snapshots.

**Reason:** a delayed historical observation can become the limiting information boundary even when the current bar is available earlier. Decision time and next-open eligibility must never precede any input.

## D-044 — Rolling feature lineage hashes every source record in its window

`FeatureLineage` includes the ordered `input_record_ids` for the complete feature window, with the current source record last. Stateful features populate this tuple from their snapshot-compatible state. The lineage digest and therefore feature-result identity change if any source record in the window changes, even when the numerical values happen to be equal.

## D-045 — First valid observation after a daily gap begins the new warm-up

When a daily gap is detected, invalidate the prior feature state, emit the `MISSING_OBSERVATION` invalidation result, reset the operator, and process the current valid bar as observation one of the new contiguous sequence. The current result remains invalid with status `MISSING_OBSERVATION`, but its warm-up count reflects that accepted current bar. This preserves the Stage 1 recovery boundary: after a missing interval, the first valid 28-day momentum output occurs after 29 subsequent consecutive valid closes, not 30.


## ADR D-042 — Stage 5.4 invalid-instrument allocation precedence (owner-approved 2026-12-29)

**Status:** ACCEPTED  
**Decision:** Option 1 — preserve the accepted Stage 1 invalid-instrument behavior.  
**Scope:** Stage 5.4 multi-instrument evaluation and target portfolio proposal construction.

### Conflict

Stage 5 §8.6 introduced STRICT_ALL_ELIGIBLE as its default completeness policy, under which one eligible instrument with missing/invalid data invalidates the entire target proposal. The accepted Stage 1 contract instead excludes an invalid instrument with zero target weight while allowing otherwise valid instruments to continue. These behaviors conflict.

### Precedence

The Stage 5 specification explicitly gives accepted Stage 1 specifications, contracts and invariants precedence over later-stage additions. Stage 1 is not amended. Stage 5.4 must preserve the earlier contract. The later STRICT_ALL_ELIGIBLE default is not adopted for the baseline implementation.

### Governing behavior

The explicit policy identifier is STAGE1_EXCLUDE_INVALID_INSTRUMENT. Each configured instrument is evaluated independently:
- Valid LONG: participates in equal-weight allocation.
- Valid FLAT: receives zero weight.
- Invalid data, missing feature or invalid decision: receives zero weight, is excluded from the allocation denominator, and retains its structured failure reason.
- Ineligible or unknown PIT membership: receives zero weight and is separately classified; unknown is never assumed active.
- A single invalid instrument does not invalidate otherwise valid instruments.
- If all eligible instruments are invalid, or there are no valid LONG signals, no target portfolio proposal is emitted.
- If no instruments are eligible, return NO_ELIGIBLE_INSTRUMENTS rather than a fabricated zero portfolio.

For valid LONG set L, N=|L| and w_i=1/N for i in L; all other configured instruments receive w_i=0. The denominator contains only valid LONG instruments.

### Instrument-level versus portfolio-level failure

Data and feature validity failures are instrument-level outcomes and do not abort other instruments. Structural proposal failures—duplicate or missing evaluation identities, universe revision mismatch, decision-context mismatch, negative weights, exposure violations, non-deterministic serialization or digest mismatch—fail the proposal build closed.

### Required invariants and evidence

- Isolation: an instrument failure cannot mutate another instrument's feature or strategy state.
- Determinism: canonical ordering and identical inputs yield identical weights and proposal digest.
- Traceability: every invalid or ineligible exclusion carries a reason code and explanation.
- Fail-closed: invalid/ineligible instruments never receive nonzero weight.
- No silent recovery: missing or invalid features are never imputed or mapped to FLAT.
- Auditability: proposal metadata reports eligible, valid, invalid, LONG and FLAT counts.
- Regression tests prove a single invalid instrument does not invalidate valid LONG instruments.
- Existing Stage 1 implementation and tests remain unchanged.

The owner explicitly approved this decision and authorized Stage 5.4 implementation. This ADR does not authorize Stage 6 accounting or execution behavior.
