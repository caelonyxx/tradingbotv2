# Stage 8.2 — Temporal Integrity and Look-Ahead Detection

**Stage:** 8.2  
**Branch:** `stage-8/chunk-8.2-temporal-integrity`  
**Status:** Design baseline; implementation follows  
**Authority:** Stage 8 specification §3

## 1. Timestamp model

The existing system deliberately separates:
- Event timestamp and scheduler barrier timestamp (`EventEnvelope`).
- Bar observation boundary (`DailyBar.bar_end_ns`).
- Source publication timestamp, where the source provides it.
- Logical availability timestamp (`DailyBar.available_at_ns`, `FeatureResult.available_at_ns`).
- Physical ingestion timestamp (`DailyBar.physical_ingested_at_ns`).
- PIT knowledge timestamp and immutable snapshot cutoff (`PITCandidate.knowledge_ts_ns`, `as_of_ingest_ns`).
- Feature processing timestamp (`FeatureResult.computed_at_ns`).
- Strategy decision timestamp (`StrategyDecision.decision_ts_ns`).
- Execution eligibility and fill timestamps (`StrategyDecision.eligible_execution_ts_ns`, `OrderIntent.eligible_execution_timestamp_ns`, `Fill.timestamp_ns`).

These are not interchangeable. Physical ingestion is not substituted for logical availability, and bar end is not assumed to equal publication or availability.

## 2. Auditor contract

The read-only `TemporalIntegrityAuditor` returns immutable findings with:
- Stable finding code.
- Subject identity and subsystem.
- PASS/FAIL/INDETERMINATE result.
- Expected and observed timestamps, when applicable.
- Severity and actionable diagnostic.

Audit operations:
1. Feature result: observation, availability and computation must all be no later than the decision.
2. Daily bar: completed bar end and logical availability must precede the decision. SOURCE availability must be supported by the source publication timestamp. MODELED availability must retain model ID and parameters. UNKNOWN availability is INDETERMINATE, not a pass.
3. PIT candidate: valid-time interval must contain the decision; knowledge time must be known and no later than the decision; logical ingestion availability must be no later than the immutable snapshot cutoff.
4. Strategy decision: execution eligibility must not precede decision availability and must equal the first UTC daily open boundary at or after the decision.
5. Order/fill: intent eligibility must match the accepted next-open boundary; fill time must not precede that eligible execution opportunity.

The auditor does not call the production decision or execution routine to derive expected timestamps. UTC day-boundary calculations are re-derived independently.

## 3. Causality and perturbation

The primary leakage test runs the complete registered Stage 5 feature pipeline twice:
- Baseline dataset.
- Dataset with identical observations through a selected cutoff and materially altered observations strictly after that cutoff.

For every observation at or before the cutoff, compare all feature values, validity states, warm-up counts and temporal metadata. Feature outputs must be invariant. Run multiple cutoffs, including before and after the longer feature warm-up windows.

The two runs use isolated orchestrators and distinct dataset-revision identities. The comparison intentionally excludes content IDs that should differ with the changed future dataset revision; it compares the historical calculations and their causal timestamps.

## 4. Data-alignment cases

- Missing UTC daily sessions: verify accepted feature reset/warm-up behavior; do not fill missing bars.
- Duplicate event identity: identical replay is idempotent; different content under the same event ID is rejected.
- Duplicate/out-of-order observation timestamps: reject or classify according to the accepted feature/event contract.
- Cross-instrument interleaving: feature state remains partitioned by instrument and dataset revision.
- Timezone/DST: canonical timestamps are integer UTC epoch nanoseconds. Daily boundaries are fixed UTC intervals; local DST changes cannot shift a UTC bar boundary.
- Delayed publication and late-arriving records: logical availability and PIT knowledge/snapshot cutoffs determine visibility, not the observation date alone.
- Asynchronous publication: each instrument/record uses its own availability timestamp; no cross-instrument forward-fill is introduced.

## 5. Acceptance evidence

Stage 8.2 requires:
- No unexplained future-data dependency.
- No decision before required feature availability.
- No order eligibility before decision availability.
- No fill before the applicable execution opportunity.
- Historical outputs invariant under future-only perturbation across multiple cutoffs and feature families.
- Timestamp alignment and PIT revision selection consistent with accepted Stage 3–6 contracts.
- Unknown availability reported as INDETERMINATE with an actionable diagnostic.
- Full Python 3.11/3.12/3.13 regression, existing coverage gates, Ruff, formatting and strict mypy passing.

## 6. Carried limitation

Stage 6.5 now supplies a daily historical backtest runner and performance analytics, independently validated in draft PR #38. However, it is not yet integrated into this Stage 8 release-candidate branch. Stage 8.2's existing temporal evidence has not yet been rerun against the Stage 6.5 runner, so end-to-end backtest temporal behavior remains INDETERMINATE / HIGH for this release candidate until integration and fresh temporal verification.
