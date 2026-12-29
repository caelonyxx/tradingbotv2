# Stage 4.5 — Independent Numerical and Dataset Parity

**Status:** PASS_WITH_DOCUMENTED_SCOPE  
**Branch:** `stage-4/chunk-4.5-numerical-parity`  
**Validated implementation commit:** `913a15102f7f8a2b86018967c2ded78b92a13cdd`  
**Final matrix run:** `52330721866`

## Acceptance evidence

### Independent numerical references

`tests/unit/computation/test_numerical_reference_parity.py` validates the stateful operators against independent formulations:

- Welford expanding mean and variance against a two-pass batch calculation.
- Rolling covariance against a two-pass centered cross-product reference.
- EMA against an independent scalar recurrence.
- EWMA variance and covariance against independently maintained recurrence state for both zero-mean and recursive-mean conventions.
- Adversarial rolling-variance windows covering large offsets, alternating signs, constant values, and adjacent representable floats.

The rolling-covariance differential comparison uses a relative tolerance of `1e-9` and absolute tolerance of `2e-8` to account for bounded floating-point cancellation in near-zero results. Production formulas and tolerances are unchanged by this test-only adjustment.

### Future-event perturbation

`tests/integration/engine/test_computation_replay_parity.py` runs the same eligible market-data event prefix twice. The perturbed run additionally admits future events beyond the diagnostic replay cutoff. The operator snapshot bytes are identical at the cutoff; the future events remain queued and do not influence pre-cutoff numerical state.

### Restart and checkpoint parity

The integration test checkpoints rolling mean, rolling variance, and EMA operator snapshots together with the scheduler state. It then verifies that:

1. uninterrupted continuation after the checkpoint,
2. recovery from the checkpoint followed by replay of the remaining journal, and
3. a clean full replay

produce identical operator snapshot bytes.

### Stage 3 dataset integration

`tests/integration/data/test_stage3_computation_parity.py` creates and freezes an immutable Stage 3-style Parquet dataset revision, registers its manifest in the dataset catalog, queries the pinned revision through `MarketDataQueryService`, and applies strict PIT selection with both decision-time knowledge and immutable snapshot cutoffs. A future-knowledge revision and an after-snapshot revision are excluded before the selected bars are fed into rolling mean, rolling variance, and EMA. The outputs match independent batch/recurrence calculations.

## Final validation

GitHub Actions run `52330721866` passed on Python 3.11, 3.12, and 3.13:

| Gate | Result |
|---|---:|
| Full repository tests | 556 passed per Python version |
| Dedicated computation tests | 93 passed |
| Dedicated computation coverage | 99% |
| Event-engine coverage | Passed |
| Scheduler coverage | Passed |
| Replay coverage | Passed |
| Ruff lint | Passed |
| Ruff formatting | Passed |
| Strict mypy | Passed |

## Scope

Stage 4.5 adds independent and integration acceptance tests; it does not alter production numerical formulas. Stage 4.4 remains the accepted implementation layer. Stage 4.5 does not authorize strategy/alpha logic, portfolio accounting, OMS, execution simulation, or live connectivity.

**Acceptance decision:** PASS. Independent references, future-event isolation, operator checkpoint/restart parity, and Stage 3 dataset/PIT integration are all covered and the complete Python-version quality matrix is green.
