# Stage 5 — Implementation Traceability

**Snapshot:** 2026-12-29  
**Scope represented:** Chunks 5.1, 5.2, 5.3 and 5.4  
**Stage status:** COMPLETE WITH DOCUMENTED LIMITATIONS; Chunks 5.1–5.4 accepted.

## 1. Authority and upstream contracts

| Stage 5 requirement | Implementation | Verification |
|---|---|---|
| Canonical Stage 3 daily bars and PIT context | `features/execution_context.py`, wrapping canonical `DailyBar` | Feature context and event-handler tests |
| Stage 4 rolling operators and snapshots | `features/operator_features.py`, `features/window_state.py`, feature-specific state classes | Feature snapshot, operator parity and restore tests |
| Stage 4 event sequencing | `features/events.py`, `features/event_handler.py` | Feature event idempotency, causality and integration tests |
| Deterministic identity/serialization | `features/results.py`, `features/lineage.py`, `features/cache.py` | Stable identity, lineage and cache tests |

## 2. Chunk 5.1 — Feature registry and orchestration

| Requirement | Implementation |
|---|---|
| Stable identifiers, metadata, versions | `features/identifiers.py`, `features/metadata.py` |
| Typed parameters and canonical hashes | `features/parameters.py` |
| Typed feature/state/result contracts | `features/base.py`, `features/results.py`, `features/validity.py` |
| Explicit registration and registry snapshots | `features/registry.py`, `features/catalog.py` |
| Deterministic dependency DAG | `features/dependency_graph.py` |
| Immutable PIT execution context | `features/execution_context.py` |
| Orchestration, dependency propagation, idempotency | `features/orchestration.py`, `features/event_handler.py` |
| Cache identity and revision invalidation | `features/cache.py` |
| Ordered lineage and snapshot compatibility | `features/lineage.py`, `features/snapshots.py` |

## 3. Chunk 5.2 — 28-day momentum strategy

| Requirement | Implementation | Verification |
|---|---|---|
| Canonical 28-day close-return feature | `features/price/momentum.py` | Golden positive, negative, zero and warm-up tests |
| Decimal-exact direction at zero boundary | Exact-sign output on the momentum result | Exact threshold and differential reference tests |
| LONG / FLAT / invalid distinction | `strategies/momentum_28d/decisions.py`, `strategy.py` | Invalid input never becomes valid FLAT |
| Next-open eligibility | `strategies/momentum_28d/strategy.py` | Availability-aware timing tests |
| Independent mathematical reference | `strategies/momentum_28d/reference.py` | `tests/unit/strategies/test_momentum_28d.py` and feature reference tests |

No claim of legacy source-code parity is made: D-040 documents that the original source implementation was unavailable. Mathematical and signal behavior is verified against the Stage 1 authoritative definition.

## 4. Chunk 5.3 — Quantitative feature library

| Feature family / IDs | Implementation | Independent reference |
|---|---|---|
| F01–F03: simple/log returns and 7/14/28/56/90-day momentum | `features/price/returns.py`, `features/price/momentum.py` | `features/references/price_reference.py` |
| F04–F06: sample realized volatility, annualization, zero-mean EWMA | `features/volatility/realized.py`, `features/volatility/ewma.py` | `features/references/volatility_reference.py` |
| F07–F09: SMA20/50/100, SMA spread and trend regime | `features/trend/moving_averages.py` | `features/references/trend_reference.py` |
| F10–F13: log quote volume, rolling mean/median and causal z-score | `features/volume/quote_volume.py`, `features/operator_features.py` | `features/references/volume_reference.py` |
| F14–F15: 90-day rolling high and close drawdown | `features/price/drawdown.py` | `features/references/price_reference.py` |
| F16–F18: volatility, momentum and combined descriptive regimes | `features/regime/combined.py` | `features/references/volatility_reference.py`, `features/references/regime_reference.py` |

The registry explicitly registers all specified parameterized windows. The 28-day momentum strategy consumes the shared canonical momentum feature; it does not duplicate the formula. The descriptive regimes do not modify the baseline strategy.

## 5. Verification evidence

Latest complete CI run for the feature branch, Python 3.11, 3.12 and 3.13:

- Full repository test suite: **799 passed**.
- Stage 5 feature suite: **216 passed**.
- Stage 5 feature-package coverage: **96%** against a 95% gate.
- Stage 4 event-engine, scheduler, replay and computation coverage gates: passed.
- Ruff lint: passed.
- Ruff format check: passed.
- Strict mypy: passed.

The test suite includes deterministic formula references, warm-up and gap-reset cases, invalid-dependency propagation, state snapshots/restoration, event idempotency, instrument/revision isolation, cache invalidation and future-observation perturbation.

## 6. Chunk 5.4 — Multi-instrument strategy and target proposals

| Requirement | Implementation | Verification |
|---|---|---|
| Independent per-instrument strategy evaluation | `strategies/multi_instrument.py:MultiInstrumentStrategyEngine`, `MultiInstrumentEvaluation` | Instrument-local failure and valid-peer continuation tests |
| PIT universe eligibility | `UniverseInstrument`, `classify_universe_member` | Listing/delisting/status and knowledge/snapshot-cutoff tests |
| Explicit completeness semantics | `CompletenessPolicy`; strict applies to unknown universe evidence only | STRICT_ALL_ELIGIBLE and VALID_SUBSET tests |
| Stage 1 invalid-instrument precedence | `MultiInstrumentProposalEngine` | One invalid instrument does not invalidate valid LONG instruments |
| Equal-weight allocation | Decimal equal weight over valid LONG count; ROUND_DOWN at 1e-12 | Denominator, no-residual and gross-exposure tests |
| Immutable proposal and audit | `TargetPortfolioProposal`, `AllocationAudit`, `InstrumentExclusion` | Digest, deterministic-order and exclusion-reason tests |
| Completed daily scheduler barrier | `MultiInstrumentStrategyEngine.evaluate_after_barrier` | Open-barrier rejection and completed-barrier acceptance tests |
| Feature lineage for invalid evaluations | `InstrumentExclusion.feature_result_refs`, proposal feature-lineage digest | Invalid-feature reference retention tests |
| No proposal for no LONG/all invalid | `ProposalOutcome` rejection reason | No-valid-LONG and all-invalid tests |

D-042 is accepted. Invalid strategy data is an instrument-level failure and cannot contaminate other instruments. Unknown historical universe eligibility remains a portfolio-level completeness failure under the strict policy. Successful proposals record quote currency, completeness policy/status, proposal validity, feature lineage digest, dataset revision manifest, and proposal reason. Decimal weights preserve D-041's 1e-12 ROUND_DOWN rule with no residual reassignment. Stage 6 accounting and execution simulation remain outside this scope.


## 5.4 — Multi-instrument proposals (implementation present; release-gated)

| Requirement | Implementation | Verification target |
|---|---|---|
| Historical universe classification and explicit completeness policy | `strategies/multi_instrument.py` — `resolve_universe`, `CompletenessPolicy` | Point-in-time eligibility and unknown-membership tests |
| Independent per-instrument evaluation and failure isolation | `MultiInstrumentStrategyEngine`, `MultiInstrumentEvaluation` | Invalid feature isolation and valid-peer continuation tests |
| Stage 1 allocation precedence (ADR D-042) | `MultiInstrumentProposalEngine`, `AllocationAudit`, `InstrumentExclusion` | Valid LONG equal allocation; FLAT/invalid zero weights; no proposal with no valid LONG |
| Immutable, deterministic target proposal identity and feature lineage | `TargetPortfolioProposal` and canonical content digest | Digest, ordering, metadata, and lineage invariant tests |
| Stage 4 barrier-gated production entry point | `evaluate_after_barrier` | Completed, failed, open, and mismatched barrier tests |
| Explicit decision and rejection outcomes | `ProposalOutcome` | Empty universe, strict unknown membership, and no-valid-LONG tests |

D-042 is accepted. Stage 1 invalid-instrument behavior takes precedence over Stage 5 §8.6 for per-instrument strategy-data validity. `STRICT_ALL_ELIGIBLE` remains fail-closed for unknown historical universe membership only. Invalid instruments are excluded with retained reasons and cannot enter the LONG allocation denominator. Stage 1 implementation and tests are unchanged.

The Stage 5.4 implementation and regression/property tests were merged through PR #21. Post-merge main CI run `52441966481` passed all jobs on Python 3.11, 3.12 and 3.13, including the full suite and dedicated coverage gates. Stage 5 is complete with documented limitations. No Stage 6 implementation is included.
