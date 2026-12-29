# Stage 8.6 — Evidence Registry and Release Certification Evidence

**Chunk implementation status:** PASS  
**Full research-platform release status:** BLOCKED by carried-forward high-severity gaps  
**Branch:** `stage-8/chunk-8.6-release-certification`  
**Validated code commit:** `135f9f9a3d4700954401d34cefac9573577ab783`  
**GitHub Actions:** [Run 52534309371](https://github.com/caelonyxx/tradingbotv2/actions/runs/52534309371)

## Implemented

- Immutable evidence records with canonical SHA-256 identity and explicit chunk, subsystem, category, test/audit ID, execution timestamp, repository commit, input snapshot, result, severity, severity rationale, diagnostic and artifact location.
- Deterministic append-only registry with canonical ordering, idempotent duplicate handling and content-addressed immutable snapshots.
- Formal release states: NOT_EVALUATED, IN_PROGRESS, BLOCKED, REJECTED, CONDITIONAL and CERTIFIED.
- Deterministic policy for exact release-commit matching, evidence completeness, freshness, unresolved severity and mandatory release metadata.
- Outstanding defects are promoted to explicit HIGH-severity blockers; narrowing evidence categories cannot silently waive a known defect.
- Immutable release manifest bound to project/stage identity, release-candidate ID, repository commit, Python matrix, dependency-lock SHA-256, configuration fingerprints, dataset identifiers, evidence snapshot and IDs, test results, coverage, static analysis, limitations, defects, policy inputs and decision.
- Deterministic 15-section final technical report rendered from the manifest.
- CI-enforced dedicated 95% coverage gate for evidence, registry and certification modules.

## Validation evidence

All three matrix jobs completed successfully on Python 3.11, 3.12 and 3.13:
- Full repository suite: **1,512 passed on each version**.
- Dedicated Stage 8.6 suite: **29 passed on each version**.
- Certification module coverage: **96%**.
- Evidence-record module coverage: **100%**.
- Registry module coverage: **97%**.
- Combined Stage 8.6 module coverage: **96.70%**, above the required 95%.
- Existing Stage 4–8.5 coverage gates and the integrated Stage 8.3 cross-stage gate passed.
- Ruff lint, Ruff formatting and strict mypy passed on all three versions.

The same integrated run passed the dedicated Stage 8.3 cross-stage reconciliation suite (20 tests) at **99.82%** coverage. The full CI run is attached to the exact validated code commit above. No code-quality or test failure remains on that commit.

## Carried-forward release blockers

The certification policy retains unresolved project capabilities as evidence rather than promoting them to PASS:
- Stage 6.5 historical backtest/equity-curve/trade-aggregation/performance-metrics implementation is independently validated in draft PR #38 (commit `88ac01a29ae53fb4bfa4a8934a088a20db583341`, Actions run `52546019072`; 1,319 full-suite tests, 105 dedicated tests per version, 98.62% coverage), but is not integrated into this Stage 8 release-candidate branch: **INDETERMINATE / HIGH for this release candidate**. Stage 4 itself is accepted.
- Stage 8.2 multi-timeframe behavior: unavailable / INDETERMINATE; accepted verification covers daily UTC contracts only.
- Stage 8.4 research experiment registry, multiple-testing correction and walk-forward research-selection services: unavailable / INDETERMINATE.
- Stage 7 optimizer-to-Stage 6 execution integration: INDETERMINATE; the existing RebalancePlanner contract is preserved.

The unintegrated Stage 6.5 HIGH finding prevents full platform certification for this release candidate. Passing Stage 8.6 implementation tests validates the certification machinery, not the presence of Stage 6.5 in the release candidate or the remaining research capabilities.

## Release decision

**BLOCKED — NOT CERTIFIED.** Stage 8.6 implementation acceptance passes, but the complete research platform does not meet mandatory evidence requirements. This report does not authorize deployment or live execution. No strategy, accounting, historical data or live-execution behavior was changed.
