# Stage 8.4 — Adversarial Robustness and Numerical Stress Evidence

**Status:** PASS — implemented adversarial and numerical-stress surfaces verified  
**Branch:** `stage-8/chunk-8.4-robustness-stress`  
**Code tested:** `aa6bef9b98db1d403df579b948bce330e4d59679`  
**CI run:** [52523876422](https://github.com/caelonyxx/tradingbotv2/actions/runs/52523876422)  
**Validation matrix:** Python 3.11, 3.12 and 3.13 — all jobs successful

## 1. Numerical stress evidence

A deterministic 700-observation sequence challenges rolling mean, sample variance and pair-aligned covariance with large common offsets and small representable dispersion. Each current window is compared against an independent centered two-pass reference using `math.fsum`.

The tests cross multiple 256-observation rebase boundaries. A rolling-variance snapshot taken after the rebase boundary is restored into an independent operator; all subsequent outputs match exactly at the `OperatorResult` level.

## 2. Sensitivity and invalid-gap evidence

- A controlled perturbation inside a five-observation rolling-mean window changes the output by the analytically expected perturbation divided by the window length.
- The perturbation's effect disappears once that observation is evicted.
- SKIP_INVALID retains accepted pre-gap observations by policy; RESET_ON_GAP clears them. Both policies are verified to produce the same post-gap full-window result only after the new window is complete, with their accepted counters remaining distinct.

## 3. Automated validation

| Gate | Python 3.11 | Python 3.12 | Python 3.13 |
|---|---:|---:|---:|
| Full repository test suite | PASS — 1,414 passed | PASS — 1,414 passed | PASS — 1,414 passed |
| Stage 8.1–8.3 dedicated coverage gates | PASS | PASS | PASS |
| Existing Stage 4–7 subsystem coverage gates | PASS | PASS | PASS |
| Ruff lint and formatting | PASS | PASS | PASS |
| Strict mypy | PASS | PASS | PASS |

No production modules or accepted strategy/accounting behavior were modified in this chunk. The added tests run inside the full suite and the existing Stage 4 computation coverage gate.

## 4. Decision and carried limitations

**Stage 8.4 implementation and available-surface validation: PASS.** PR #35 is open and unmerged.

The following remain INDETERMINATE and are not presented as passes:

- No dedicated research experiment registry, multiple-testing correction engine or walk-forward research-selection service was found during repository reconnaissance.
- Stage 6.5 has independently implemented and validated the historical backtest/equity-curve/trade-aggregation/performance-metrics subsystem in draft PR #38, but it is not integrated into this Stage 8 release candidate. The resulting release-candidate gap remains HIGH severity as documented in `03_STAGE_4_BACKTESTING_CALCULATION_GAP.md`.
- Stage 8.2's multi-timeframe scope remains unavailable.
- Full Stage 8 release certification remains blocked by the carried mandatory scope gaps.

This chunk verifies numerical stress, snapshot continuity and rolling-window sensitivity for the available computation surfaces. It does not create research-selection analytics, a backtest engine, or new production behavior.
