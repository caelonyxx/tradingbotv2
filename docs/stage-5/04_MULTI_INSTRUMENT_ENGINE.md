# Stage 5.4 — Multi-Instrument Strategy Engine

**Status:** Implementation in progress; acceptance pending full release gates.  
**Governing decision:** ADR D-042, owner-approved 2026-12-29.  
**Scope:** Deterministic daily Binance Spot USDT universe evaluation and immutable target proposals. No execution or accounting.

## 1. Authority and policy

Stage 1's accepted invalid-instrument behavior takes precedence over the later Stage 5 §8.6 STRICT_ALL_ELIGIBLE default. The implemented policy identifier is:

STAGE1_EXCLUDE_INVALID_INSTRUMENT

An instrument's validity is evaluated independently. An invalid instrument is excluded from the allocation denominator and assigned an explicit zero target; its structured failure reason remains in the proposal. Valid instruments continue to participate. This is not a portfolio-wide fail-fast rule.

## 2. Universe resolution

The configured universe is explicit and canonical. The resolver consumes Stage 3 MetadataLookupResult values produced with decision time and immutable snapshot cutoff. It never reads current exchange listings as a substitute.

Mapping:
- PIT ACTIVE and compatible USDT quote → ACTIVE.
- PIT INACTIVE or HALTED → SUSPENDED.
- PIT DELISTED or effective delisting boundary → DELISTED.
- Known future listing boundary → NOT_YET_LISTED.
- Missing, unknown, retracted or unavailable PIT evidence → UNKNOWN_STATUS.
- Non-USDT quote → INCOMPATIBLE_QUOTE_CURRENCY.

Unknown is not active. Not-yet-listed and delisted instruments are not treated as listed instruments with missing bars. Every universe snapshot has an explicit revision and decision boundary.

## 3. Scheduler boundary and per-instrument evaluation

The production entry point requires a Stage 4 SimulationBarrier in COMPLETED state whose boundary equals the universe decision timestamp. This is the explicit cross-sectional synchronization point: all events through the daily boundary must be processed and the source watermark must have completed the barrier before the strategy evaluator runs. The evaluator is synchronous and deterministic; it does not create a second scheduler or wall-clock trigger.


Only ACTIVE universe members are evaluated. Each instrument receives its own immutable Stage 5 StrategyContext and feature results. A missing context, rejected strategy input, invalid feature result or absent required decision becomes an instrument-level INVALID result with a stable reason code. It cannot mutate another instrument's feature state.

Unexpected programming errors are not swallowed. Only declared strategy validation/compatibility failures are converted to per-instrument invalid outcomes.

## 4. Allocation contract

Let L_t be the set of valid LONG decisions:

L_t = {i | valid_i and signal_i = LONG}, N_t = |L_t|

w_i,t = 1/N_t for i in L_t; otherwise w_i,t = 0.

The denominator contains valid LONG instruments only. Weights are constructed in canonical InstrumentId order using Decimal precision 28 and ROUND_HALF_EVEN. The final canonical LONG instrument receives the deterministic residual so the exact sum is one. Invalid and ineligible configured instruments are represented with zero target weights and explicit exclusions.

The builder returns no proposal when:
- no instrument is currently eligible;
- all eligible instruments are invalid; or
- there are no valid LONG signals (including an all-FLAT universe).

It does not manufacture a valid zero portfolio for these cases.

## 5. Proposal identity and audit

The immutable content-addressed proposal records strategy identity/version and configuration hash; decision and next-open eligibility boundaries; quote currency and universe revision; completeness policy/status; per-instrument target weights; configured, eligible, valid, invalid, LONG and FLAT counts; every excluded instrument and structured reason; decision references, feature lineage digest and dataset revisions.

Physical creation time is not part of the content identity. Proposal weights are targets, not holdings, orders, fills or accounting entries.

## 6. Explicit invariants

- An invalid instrument always receives zero weight.
- Invalid instruments never enter the valid-LONG denominator.
- A single invalid instrument does not invalidate other valid instruments.
- Missing values are never imputed or converted to FLAT.
- Identical inputs produce the same canonical weights and proposal digest.
- Input instrument ordering cannot affect the result.
- Gross and net long-only exposure cannot exceed one.
- Every excluded instrument retains a reason code and explanation.
- Stage 1 accepted implementation and tests remain unchanged.

## 7. Verification plan

Unit and property tests cover per-instrument classification, missing context, invalid decision, mixed valid/invalid universes, all-invalid and all-FLAT universes, empty active universes, non-USDT exclusion, exact Decimal residual allocation, order invariance, proposal identity and gross exposure. Integration tests must additionally bind the resolver to actual Stage 3 PIT metadata and the evaluator to the registered 28-day strategy before 5.4 can pass.
