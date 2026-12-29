# Stage 5.1 — Feature Registry and Orchestration Contract

**Status:** IMPLEMENTATION IN PROGRESS  
**Authority:** Stage 5 specification, subject to Stage 1–4 precedence

## 1. Scope

Stage 5.1 adds a typed feature-definition and orchestration layer over the existing Stage 3 canonical data model and Stage 4 numerical/event infrastructure. It does not add indicator formulas, strategy decisions, portfolio accounting, execution, or direct storage access.

Public package:

`momentum_research_lab.features`

The package currently contains:

- `identifiers.py`: stable `FeatureId`.
- `validity.py`: the eight required feature validity states and structured reasons.
- `metadata.py`: immutable metadata, typed categories, output types, dependencies, window, availability and missing-data policies.
- `parameters.py`: typed parameter fields, ranges, allowed values, cross-parameter constraints and canonical SHA-256 parameter identity.
- `execution_context.py`: immutable `FeatureContext` and a `FeatureObservation` wrapper around the canonical Stage 3 `DailyBar`.
- `base.py`: typed feature protocol, computation result and composable operator-state snapshot.
- `registry.py`: explicit feature registration and deterministic lookup/enumeration.
- `dependency_graph.py`: version-specific dependency validation and stable topological ordering.
- `results.py`: immutable typed result contract and deterministic result identity.
- `lineage.py`: deterministic source/dependency lineage digest.
- `cache.py`: content-addressed result cache with revision invalidation.
- `snapshots.py`: versioned, digest-verified feature-state snapshots composed from Stage 4 operator snapshots.
- `orchestration.py`: serial feature execution, instrument/revision state isolation, dependency validity propagation, event idempotency and explicit simulation processing time.
- `events.py`: typed Stage 5 FEATURE_UPDATED / FEATURE_INVALIDATED payloads, deterministic derived-event factories, a synchronous batch publisher adapter and an explicit Stage 5 event-registry extension.
- `event_handler.py`: a Stage 4 EventBus BAR_CLOSE handler. It resolves the exact source reference from the immutable Stage 3 dataset revision, verifies the bar and event identities/availability, re-applies the Stage 3 strict PIT selector against the pinned manifest cutoff, constructs FeatureContext and returns deterministic derived events through HandlerResult.

The numerical comparator is exported from `momentum_research_lab.computation` as `NumericalTolerance`, `NumericalComparison` and `compare_float64`. Stage 4's incremental operators remain the only rolling-state implementation.

## 2. Registration and identity

Registration is explicit; imports do not mutate a registry.

A registration is identified by:

`(feature_id, feature_version)`

A parameterized execution is identified by the registration's canonical parameter digest. Duplicate feature/version registration is rejected. Feature dependencies identify both feature ID and version. The graph rejects missing versions and cycles. Independent ready nodes are ordered lexicographically by feature ID and version.

Parameter identity is SHA-256 over Stage 2 canonical JSON serialization of validated values. Unknown parameters, type mismatch, invalid bounds, disallowed values and failed cross-parameter constraints are errors.

## 3. Context and causality

Every computation receives an immutable context containing instrument, venue, interval, observation boundary, logical availability, dataset/revision, run, source event, configuration hash, feature version, parameter hash, numerical policy version and strict-PIT mode.

The observation wrapper contains the canonical Stage 3 `DailyBar` and source-record identity; no second OHLCV schema is introduced.

The orchestrator requires an explicit `computed_at_ns`. It rejects a computation timestamp earlier than the latest required input availability. Result availability is the maximum of the source observation and dependency availability timestamps. Processing time is retained separately.

Strategies and features receive no storage path or arbitrary storage directory. A Stage 4 BAR_CLOSE reference must be resolved through an injected Stage 3 query service before constructing the feature observation. Snapshot reads are not described as strict PIT unless the Stage 3 strict PIT selector was actually used.

## 4. Result validity

A valid result must contain a value of its declared type. An invalid result must contain no value and must have a structured reason. NaN and infinities are rejected for valid numerical outputs.

The initial status vocabulary is:

- WARMING_UP
- VALID
- INVALID_INPUT
- MISSING_OBSERVATION
- STALE_INPUT
- DEPENDENCY_INVALID
- NUMERICALLY_UNSTABLE
- UNAVAILABLE

A dependency that is invalid, stale, from another instrument, from another dataset revision, or from another observation boundary produces DEPENDENCY_INVALID. It does not become a zero or FLAT result.

The framework validates status/value consistency. Individual feature implementations remain responsible for their mathematical warm-up count and strict contiguous-day reset policy.

## 5. State ownership and snapshots

State is keyed by:

`(feature_id, feature_version, parameter_hash, instrument_id, dataset_revision_id)`

The Stage 4 operator instance is owned by one feature state. No mutable operator is shared across instruments or dataset revisions.

A feature-state snapshot contains the feature identity, instrument, dataset revision, parameter hash, last processed event ID, last observation timestamp, validity status, operator snapshots, typed scalar state and a canonical SHA-256 digest. Restoration requires the exact registered feature/version and parameter hash. Operator restoration remains delegated to the Stage 4 OperatorRegistry.

## 6. Cache contract

The cache key includes feature ID/version, parameter hash, instrument, observation timestamp, dataset/revision, dependency lineage digest, numerical policy version and implementation version.

Cache insertion verifies result/key identity. Revision invalidation removes cached results from the specified dataset revision. The orchestrator only short-circuits cache reads for stateless features; stateful features must still advance their owned state in order. Only valid stateless results are currently inserted by orchestration. Cache presence does not bypass PIT, dependency, timestamp or validity checks.

## 7. Event integration

Stage 4 reserves FEATURE_UPDATED and FEATURE_INVALIDATED event types but its default registry maps them to generic entity references. Stage 5 builds a separate explicit registry extension that replaces those two definitions with typed feature payloads while retaining all other Stage 4 event definitions and stable event-type values.

FEATURE_UPDATED identifies the feature result, feature/version, instrument, observation and availability boundaries, validity, lineage and causation. FEATURE_INVALIDATED identifies the feature/instrument, affected observation, reason, source event and dependency reference.

## 8. Numerical policy

All feature values use float64 at the declared feature-computation boundary. Canonical prices/volumes remain in their Stage 3 exact representation. The comparator calculates absolute and relative error using an explicit denominator floor and an explicit absolute tolerance near zero. Nonfinite comparisons always fail.

The initial target remains relative error no greater than (10^{-12}), subject to feature-specific justified absolute tolerance. Tolerance is not widened globally to hide a mismatch.

Stage 4's count-window operators are reused. Stage 5 orchestration, not the generic operator, verifies consecutive UTC daily intervals and resets affected state on a gap.

## 9. Current limitations before 5.1 release

- Feature implementations for the 18-item catalog are intentionally deferred to 5.3.
- Strategy implementations are deferred to 5.2.
- The complete orchestration, cache, snapshot and event contracts require the full unit/integration/property test matrix before Gate 5.1 can pass.
- Stage 5.1 itself does not require SciPy. The Stage 5 numerical-reference chunk must add SciPy together with a regenerated and committed `uv.lock`. Lock refreshes must be serialized with other branch updates; do not merge a dependency change without a current lockfile.
- Historical metadata and quote-volume limitations remain those recorded in `00_STAGE_READINESS_AUDIT.md`.

## 10. Release gate

**Pre-merge evidence:** 667 tests passed on Python 3.11, 3.12 and 3.13. The Stage 5 feature-framework suite passed 103 tests with 98.74% coverage. Stage 4 event, scheduler, replay and computation coverage gates also passed. Ruff lint, Ruff formatting and strict mypy passed.

**Release status:** All 5.1 pre-merge validation gates passed on commit `50e1353ab6356198821ed17a25e8a8b7c00658c2` (Actions run `52422587574`). The subsequent audit-only documentation update does not change executable code. Gate 5.1 remains open only for pull-request merge and post-merge `main` validation.
