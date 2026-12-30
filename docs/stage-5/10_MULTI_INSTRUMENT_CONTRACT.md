# Stage 5.4 — Multi-Instrument Strategy and Proposal Contract

**Status:** ACCEPTED — merged in PR #21; post-merge Python 3.11/3.12/3.13 CI passed.  
**Authority:** Stage 1 allocation contract and owner-approved ADR D-042 (2026-12-29).  
**Scope:** Historical universe classification, independent instrument decisions, and immutable target proposals.  
**Exclusions:** Portfolio accounting, positions, cash, orders, fills, execution, live trading, and Stage 6.

## 1. Precedence and failure domains

Stage 1 §3 governs invalid-instrument allocation. Stage 5 §8.6's
`STRICT_ALL_ELIGIBLE` policy is retained only for uncertainty in historical universe
membership. It MUST NOT turn one instrument's invalid feature/decision into a portfolio-wide
failure.

Two failure domains are distinct:

- **Instrument-level:** missing/invalid feature, absent decision, or decision-context mismatch.
  Exclude that instrument, assign zero target weight, and retain a structured reason. Continue
  evaluating other eligible instruments.
- **Portfolio-level:** empty configured universe, unproven universe completeness under strict
  policy, inconsistent proposal-wide identity, or no valid signal at all. No proposal is
  emitted for these outcomes.

## 2. Point-in-time universe classification

Each configured universe member carries canonical `InstrumentIdentity` and an explicit
`InstrumentMetadataRecord` selected by the Stage 3 registry. The proposal engine independently
checks the record's logical visibility:

- `knowledge_ts_ns <= decision_ts_ns`;
- `as_of_ingest_ns <= snapshot_cutoff_ns`;
- valid-time listing/status applies at the decision timestamp;
- historical eligibility evidence must be explicit.

No current `exchangeInfo` state may be backdated. Missing evidence or UNKNOWN status is
`UNKNOWN_STATUS`. Known categories include `NOT_YET_LISTED`, `DELISTED`, `SUSPENDED`,
`INACTIVE`, and `QUOTE_INCOMPATIBLE`.

`STRICT_ALL_ELIGIBLE` rejects the portfolio outcome when any configured member's historical
eligibility is unknown. `VALID_SUBSET` is an explicit opt-in that excludes unknown members and
retains their reason. Known ineligible members are excluded with reasons under either policy.

## 3. Independent strategy evaluation

The multi-instrument strategy engine evaluates immutable `StrategyContext` objects in canonical
instrument order. The production entry point requires a completed Stage 4 `SimulationBarrier` at
the exact decision boundary; an open, failed or mismatched barrier is rejected. Expected `StrategyValidationError` failures become structured instrument-local
failure records, not synthetic feature values or decisions. Unexpected exceptions propagate; they
are not silently swallowed.

Each instrument's feature state remains owned by the Stage 5 feature orchestrator and keyed by
the existing feature/instrument/dataset-revision identity. The multi-instrument layer is a pure
consumer of immutable contexts and decisions; it does not mutate feature state.

A missing required feature never becomes a fabricated numerical value or a valid FLAT signal.

## 4. Allocation

Let L be the set of instruments with a valid decision and exact LONG direction.
For each configured instrument i:

```text
w_i = floor_to_1e-12(1 / |L|)  if i is in L and |L| > 0
w_i = 0                       otherwise
```

The denominator is exactly the number of valid LONG decisions. Valid FLAT, invalid,
missing-decision, and universe-excluded instruments are never included. Decimal arithmetic is
used and each weight is quantized down to 10^-12 per D-041; no residual is reassigned.
Gross target exposure therefore cannot exceed one.

A successful proposal carries one weight entry for every configured instrument, including
explicit zero weights for all non-LONG or excluded members. If valid signals exist but none is
LONG, every weight is zero (all cash). If no signal is valid, no proposal object is emitted.

## 5. Immutable proposal and audit

A proposal records:

- deterministic SHA-256 content identity;
- strategy ID/version and USDT quote currency;
- decision time and immutable snapshot cutoff;
- explicit completeness policy, completeness status and proposal validity;
- proposal reason;
- next-open eligible execution time;
- dataset and dataset-revision IDs, plus the canonical dataset revision manifest;
- configuration and universe revision identities;
- canonical instrument-to-Decimal-weight mapping;
- ordered strategy decision and feature-result SHA-256 references;
- a feature-lineage SHA-256 digest that includes feature references from invalid instrument evaluations;
- counts of configured, eligible, valid, invalid, LONG, FLAT, and excluded instruments;
- structured exclusion reason codes and descriptions.

Proposal output is not a portfolio snapshot and cannot mutate cash, inventory, NAV, orders, or
fills. Physical creation time is excluded from the proposal content digest. The initial proposal
manifest contains the single configured dataset revision used by the daily multi-instrument run.

## 6. Required invariants and regression coverage

1. One instrument's validation failure cannot mutate another instrument's feature state.
2. Canonical input ordering makes identical inputs produce identical proposal identity and output.
3. Every excluded instrument retains a reason code and description.
4. Invalid or excluded instruments always receive zero weight.
5. No missing/invalid feature is silently recovered or replaced.
6. Audit metadata exposes valid, invalid, LONG, FLAT, eligible, configured, and excluded counts.
7. No proposal is emitted when all instruments are invalid. Valid signals with no LONG produce
   an all-cash proposal.
8. Universe metadata must satisfy both PIT cutoffs before it can establish eligibility.
9. The equal-weight denominator includes valid LONG instruments only.
10. Total target exposure never exceeds one.

Regression tests cover mixed valid/invalid instruments, missing decisions, all-invalid and no-LONG
cases, strict and subset universe completeness, unknown status, listing/delisting boundaries,
quote mismatch, PIT visibility, deterministic permutations, duplicate inputs, and context mismatch.

## 7. Implementation traceability

Implementation: `src/momentum_research_lab/strategies/multi_instrument.py`. Regression suite:
`tests/unit/strategies/test_multi_instrument.py`. Decision: `DECISIONS.md` D-042.

## 8. Acceptance evidence

The acceptance gate passed on 2026-12-29. PR #21 was merged to `main` as `52ce941a9a399de5b9f5404ac0a40f99706ad99e`. The post-merge main workflow run `52441966481` completed successfully across Python 3.11, 3.12 and 3.13. Every job passed: full repository tests, Stage 5 feature-framework and multi-instrument coverage gates, Stage 4 event-engine/scheduler/replay/computation coverage gates, Ruff lint, Ruff formatting and strict mypy. D-042 did not waive any test or release gate.
