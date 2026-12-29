# Stage 8.6 — Evidence Registry and Release Certification

**Chunk:** 8.6  
**Branch:** `stage-8/chunk-8.6-release-certification`  
**Authority:** `docs/stage-8/01_VERIFICATION_ARCHITECTURE.md` §§3–7.

## 1. Objective

Implement the immutable evidence registry, explicit severity/result policy, deterministic release decision, content-addressed release manifest and final technical report. Certification consumes evidence; it does not create, upgrade, repair or infer evidence.

## 2. Evidence record contract

Every record retains:
- SHA-256 `evidence_id` over canonical evidence content.
- Chunk (8.1–8.6), owning subsystem, evidence category and stable test/audit ID.
- UTC epoch-nanosecond execution time.
- Full lowercase 40-character repository commit and immutable input snapshot identity.
- Explicit result, severity, nonempty severity justification, diagnostic and stable artifact location.

The canonical evidence identity deliberately excludes only `executed_at_ns`, which is retained as execution metadata. A record with altered substantive content cannot retain its prior identity. The registry is append-only: appending an identical identity is idempotent; conflicting duplicate identity is rejected.

## 3. Registry and snapshot

- Registry records are immutable and sorted by chunk, subsystem, category, test/audit ID and evidence ID.
- Batch append is value-based and returns a new registry; no prior registry or snapshot is mutated.
- Snapshots contain the complete retained records and a SHA-256 over canonical bytes.
- Duplicate IDs, noncanonical order and digest mismatch fail closed.

## 4. Certification policy

Required evidence categories are architecture, mathematical, temporal, accounting, robustness, reproducibility, regression, static-analysis, performance, documentation, auditability and operational. Callers may explicitly narrow this set for a scoped certification; the default policy requires all categories.

Severity and result remain separate:
- CRITICAL failures produce REJECTED; other CRITICAL or HIGH unresolved findings produce BLOCKED.
- MEDIUM unresolved findings produce CONDITIONAL only when required evidence categories and release metadata are otherwise complete. Missing categories or metadata keep the decision IN_PROGRESS.
- LOW findings are retained in the manifest and report but do not block by themselves.
- Any nonempty `outstanding_defects` entry is promoted to an explicit HIGH-severity finding and keeps the decision BLOCKED until resolved; a caller cannot bypass a known defect by narrowing required evidence categories.
- An empty evidence registry produces NOT_EVALUATED.
- FAIL, INDETERMINATE and NOT_RUN are never converted to PASS.
- Every required category needs at least one fresh PASS record.
- Evidence from the future is invalid. Stale passing evidence cannot satisfy required category coverage.
- The caller supplies evaluation time and maximum evidence age; no ambient clock or network dependency is used.

The release decision is CERTIFIED only when all required categories have fresh passing evidence, release metadata is complete, and no unresolved findings remain above LOW. Evidence must refer to the exact release-candidate commit. Otherwise the decision is NOT_EVALUATED, IN_PROGRESS, CONDITIONAL, BLOCKED or REJECTED according to the deterministic severity/completeness policy.

## 5. Immutable release manifest and report

The manifest binds project/stage identity, release-candidate ID, repository commit, Python compatibility matrix, exact dependency-lock digest, configuration fingerprints, dataset identifiers, evidence snapshot and evidence IDs, test results, coverage, static-analysis results, known limitations, outstanding defects, policy inputs, deterministic decision and ordered findings. It contains all 15 required technical-report sections. Its canonical SHA-256 is its immutable identity. Incomplete metadata is retained as an explicit incomplete manifest for NOT_EVALUATED, IN_PROGRESS, BLOCKED or REJECTED outcomes; it cannot be represented as CERTIFIED. The human-readable report is rendered solely from that manifest and cannot upgrade evidence.

## 6. Mandatory carried-forward gaps

The registry and policy must preserve, not suppress:
- Stage 8.1's INDETERMINATE / HIGH Stage 6.5 integration gap: the backtest/equity-curve/trade-aggregation/performance-metrics implementation is independently validated in draft PR #38 but is not present in this Stage 8 release candidate.
- Stage 8.2's unavailable multi-timeframe surface.
- Stage 8.4's unavailable research experiment registry, multiple-testing correction and walk-forward selection services.

A passing Stage 8.6 test suite validates the certification implementation only. It does not imply that the research platform is certified.

## 7. Acceptance evidence

1. Evidence records validate canonical identity, schema, timestamp, commit, explicit result/severity and a nonempty severity justification.
2. Registry append is immutable, deterministic, idempotent for identical records and rejects conflicts.
3. Snapshot order and digest are stable and verifiable.
4. Certification deterministically evaluates category completeness, severity and freshness.
5. Missing, stale, future, failed, indeterminate and not-run evidence cannot be silently accepted.
6. CRITICAL failures reject; other CRITICAL/HIGH findings block; MEDIUM findings yield CONDITIONAL only when evidence and release metadata are otherwise complete; LOW findings remain visible without independently blocking.
7. Release manifest bytes/hash and final report are deterministic for identical inputs.
8. Full Python 3.11/3.12/3.13 tests, dedicated Stage 8.6 coverage, existing coverage gates, Ruff, formatting and strict mypy pass.

## 8. Explicit exclusions

This chunk does not implement backtest/performance analytics (separately delivered by Stage 6.5 in draft PR #38), add multi-timeframe market data, build a research-selection service, alter strategy/accounting behavior, connect to a live venue or authorize deployment. Integration of Stage 6.5 and fresh Stage 8 verification remain required.
