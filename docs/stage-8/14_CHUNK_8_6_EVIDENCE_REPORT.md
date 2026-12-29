# Stage 8.6 — Evidence Registry and Release Certification Evidence

**Status:** IMPLEMENTATION IN PROGRESS — validation pending  
**Branch:** `stage-8/chunk-8.6-release-certification`  
**Base:** Stage 8.5 validated branch

## Implemented

- Immutable evidence records with canonical SHA-256 identity and explicit chunk, subsystem, category, test/audit, execution timestamp, repository commit, input snapshot, result, severity, diagnostic and artifact location.
- Deterministic append-only registry with canonical ordering, idempotent duplicate handling and content-addressed immutable snapshots.
- Deterministic release policy requiring fresh PASS evidence for each required category, rejecting future/stale evidence and preserving unresolved results.
- Explicit severity policy: CRITICAL failures produce REJECTED; other CRITICAL/HIGH unresolved findings produce BLOCKED; MEDIUM unresolved findings produce CONDITIONAL only when required evidence and release metadata are complete; LOW findings remain visible and do not block by themselves. Nonempty outstanding-defect entries are promoted to HIGH-severity blockers.
- Immutable release manifest bound to the exact evidence snapshot, repository commit, policy inputs, decision and ordered findings.
- Deterministic Markdown technical report rendered from the release manifest.

## Validation

The dedicated Stage 8.6 test suite and full Python 3.11/3.12/3.13 CI matrix are pending. No acceptance result is claimed until the exact branch head passes all required gates.

## Carried-forward release blockers

- Stage 4 historical backtest/equity-curve/trade-aggregation/performance-metrics: INDETERMINATE / HIGH.
- Stage 8.2 multi-timeframe behavior: unavailable / INDETERMINATE.
- Stage 8.4 research experiment registry, multiple-testing correction and walk-forward research-selection services: unavailable / INDETERMINATE.

The certification policy is designed to preserve these findings. A passing Stage 8.6 implementation test suite is not evidence that the research platform itself is certified.

## Release decision

**BLOCKED pending validation and complete evidence.** No release certification, deployment approval or live-execution capability is claimed.
