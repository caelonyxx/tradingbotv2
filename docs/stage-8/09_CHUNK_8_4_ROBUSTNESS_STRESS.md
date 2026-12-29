# Stage 8.4 — Adversarial Robustness, Numerical Stress and Sensitivity

**Chunk:** 8.4  
**Branch:** `stage-8/chunk-8.4-robustness-stress`  
**Authority:** `00_REPOSITORY_RECONNAISSANCE.md` §3 and `01_VERIFICATION_ARCHITECTURE.md` independence/tolerance policy  
**Scope:** Verification-only adversarial tests against existing accepted interfaces.

## 1. Objective

Challenge existing Stage 2–7 behavior under malformed inputs, numerical extremes, state corruption, failure injection and controlled perturbations. The test harness must not change production strategy, accounting, execution or risk behavior.

## 2. Test categories

### 2.1 Malformed-input and failure-injection

- Reject non-finite, malformed, out-of-order and identity-inconsistent observations according to each existing subsystem's declared policy.
- Verify invalid-input policies remain distinct: REJECT, SKIP_INVALID and RESET_ON_GAP.
- Corrupt immutable snapshots and checkpoints; verify schema, hash, state and configuration guards fail closed.
- Inject missing, duplicate, conflicting and untracked fill/record identities; verify no silent double application or reconciliation pass.
- Exercise singular, asymmetric, non-finite and invalid-dimensional covariance inputs and unavailable alpha/cost evidence.

### 2.2 Numerical stress

- Use deterministic long-horizon sequences crossing rolling-operator rebase boundaries.
- Compare rolling mean, sample variance and covariance with independent centered two-pass references.
- Include large common offsets with small representable dispersion, alternating signs, near-constant windows, overflow and underflow boundaries.
- Compare exact discrete/Decimal state exactly and floating-point values only with documented, scale-appropriate tolerances.
- Require explicit NUMERICALLY_UNSTABLE or invalid/indeterminate outcomes for unsupported numerical states; never coerce overflow/NaN into a valid zero.

### 2.3 Sensitivity and perturbation

- Perturb a single observation while it is inside a rolling window; verify the output response against the independent direct formula.
- Verify the perturbation's effect disappears once the observation is evicted.
- Inject invalid gaps and prove pre-gap state does not leak through RESET_ON_GAP.
- Keep causal future-only invariance tests owned by Stage 8.2; do not duplicate them or confuse sensitivity with look-ahead detection.

### 2.4 Research-selection diagnostics

The reconnaissance inventory does not identify a dedicated backtest experiment registry, multiple-testing correction engine or walk-forward research-selection service. Stage 8.4 must not invent these capabilities; they remain INDETERMINATE. The historical backtest/performance subsystem has since been implemented separately as Stage 6.5 and independently validated in draft PR #38, but is not integrated into this Stage 8 release candidate. Its release-candidate gap is carried into the final evidence report.

## 3. Independence and safety

- Expected numerical values are derived from primitive inputs using separate direct equations.
- Do not call production operators to generate expected values.
- Do not mutate production snapshots, historical data, ledger state or optimization inputs while testing.
- Tests use deterministic fixtures and bounded iteration counts; no wall-clock dependence or random unseeded behavior.
- No production files are changed solely to make adversarial tests pass. A discovered production defect must be isolated, documented and addressed only under the owning stage's approved contract.

## 4. Acceptance evidence

1. Adversarial tests cover malformed values, invalid-state transitions, snapshot corruption and reconciliation failure behavior across available surfaces.
2. Long-horizon numerical outputs reconcile with independent references through multiple rebase boundaries.
3. Sensitivity behavior matches the accepted rolling-window definitions and evicted observations cease to influence current output.
4. No invalid or non-finite input is silently converted into valid output.
5. Full Python 3.11/3.12/3.13 regression, all established subsystem coverage gates, dedicated Stage 8.1–8.3 gates, Ruff, formatting and strict mypy pass.
6. The evidence report distinguishes passed tests from unavailable research-selection/backtest capabilities.

## 5. Explicit exclusions

This chunk does not implement a research experiment registry, multiple-testing correction, walk-forward optimizer, new strategy, new risk limits or live execution. Backtest orchestration and performance analytics are outside Stage 8.4 and have been separately delivered by Stage 6.5; integration into the Stage 8 release candidate remains pending.
