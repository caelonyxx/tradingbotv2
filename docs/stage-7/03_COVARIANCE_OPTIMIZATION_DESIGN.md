# Stage 7.2 — Covariance and Optimization Design

**Project:** Momentum Research Lab / TradingBotV2  
**Chunk:** 7.2 — Covariance & Optimization Engine  
**Branch:** `stage-7/chunk-7.2-covariance-optimization`  
**Status:** IMPLEMENTED AND ACCEPTED — see [04_CHUNK_7_2_ACCEPTANCE_REPORT.md](04_CHUNK_7_2_ACCEPTANCE_REPORT.md).

## 1. Existing contracts and reuse

| Owner | Existing contract | Stage 7.2 integration |
|---|---|---|
| Stage 2 | InstrumentId, Money, Price, Quantity, TimestampNs, canonical serialization | Strong IDs, financial units, timestamps and deterministic result serialization |
| Stage 3 | DailyBar with bar start/end, available_at_ns, source/dataset revision lineage | Causal market-data boundary; no observation before availability |
| Stage 4 | Deterministic scheduler, event ordering, snapshots and replay | Decision-time ordering and reproducibility |
| Stage 5 | DailyCloseReturnFeature and immutable FeatureResult | Simple/log daily return values, validity, observation/availability/computation timestamps and feature lineage |
| Stage 5 | StrategyDecision and TargetPortfolioProposal | LONG/FLAT decisions and portfolio eligibility; do not reinterpret momentum_value as expected future return |
| Stage 6.1 | AccountSnapshot, CashState, PositionState | Immutable NAV, available/reserved cash, current holdings and valuation status |
| Stage 6.3 | ExecutionCostEngine.calculate_fill_terms and ExecutionCostTerms | Candidate-specific estimated transition costs; unavailable/unmodeled components fail closed |
| Stage 7.1 | PortfolioConstraintEvaluator and immutable constraint configuration | Authoritative preflight, candidate and post-solver constraint evaluation |

NumPy and SciPy are already declared project dependencies. No new numerical dependency is required.

## 2. Return observation contract

Stage 5 already provides `price.simple_return.1d` and `price.log_return.1d` as immutable FeatureResult records. Stage 7.2 will adapt these records into a typed ReturnObservation rather than silently recalculate or substitute returns.

The adapter will verify feature ID/unit, numeric type, validity state, and decision-time availability. It will preserve FeatureResult ID, lineage digest, dataset/revision, observation timestamp, available timestamp and computed timestamp. Invalid feature results remain invalid observations with their original reason; no forward-fill or fabricated value is permitted.

The covariance estimator will:
- use an explicitly configured return convention and observation frequency;
- select the latest configured observation window by observation timestamp;
- align instruments on exact timestamps;
- use a documented COMPLETE_CASE policy as the initial estimator;
- drop incomplete rows and record per-instrument and total missing counts;
- never forward-fill or synthesize returns;
- exclude records unavailable or uncomputed at the decision timestamp;
- require at least two complete observations and return a structured failure otherwise.

Pairwise covariance is not the baseline: independently paired samples can produce a non-positive-semidefinite matrix. It may only be added with an explicit policy and PSD remediation design.

## 3. Alpha input gap — no implicit conversion

The accepted Stage 5 StrategyDecision contains a historical 28-day momentum value and an exact LONG/FLAT sign. It does **not** contain a calibrated expected-return forecast. The momentum value is a trailing realized return, not an expected future return.

Stage 7.2 will therefore define a typed AlphaEstimate input containing expected return per covariance observation period, return convention/frequency, forecast horizon, signal and availability timestamps, validity, model ID/version, and feature-lineage references. Missing or invalid forecasts for eligible instruments produce structured failure. There is no zero default and no conversion from momentum_value to expected return.

A calibrated alpha-forecast provider is not currently present in the accepted Stage 1–6 repository. Stage 7.2 can implement and verify the typed input and optimizer against controlled forecasts, but production end-to-end optimization remains unavailable until an explicitly approved forecast provider supplies AlphaEstimate records. Stage 7.2 must not rewrite Stage 5 or invent a forecast calibration.

## 4. Covariance estimator

Baseline estimator: conventional sample covariance over complete-case rows:

[
\Sigma = \frac{1}{T-1}(R-\bar R)^T(R-\bar R)
]

Instrument ordering is canonical by InstrumentId. Matrix values use float64 because the accepted Stage 5 return feature emits float64. Inputs must be finite; matrix dimensions, symmetry, eigenvalues, PSD status and condition number are retained.

The result records:
- return convention and frequency;
- observation window start/end and count;
- instrument matrix order;
- complete-case and missing-observation counts;
- raw covariance, final covariance and correlation;
- per-instrument variance;
- PSD and symmetry diagnostics;
- condition number and eigenvalue diagnostics;
- annualization factor, if explicitly configured;
- regularization method/parameter and before/after diagnostics;
- input FeatureResult IDs and lineage digest.

Regularization is explicit and recorded. Initial supported methods are NONE, DIAGONAL_LOADING and EIGENVALUE_FLOOR. A defective matrix is never replaced by an arbitrary identity matrix. A matrix that remains invalid after configured regularization fails closed.

The optimizer uses per-period covariance with per-period alpha estimates. Annualized volatility is a separate reported metric derived only from an explicitly configured periods-per-year factor. Daily data does not imply 252 or 365 periods per year automatically.

## 5. Portfolio risk calculations

For weight vector (w):

[
\sigma_p^2=w^T\Sigma w, \qquad \sigma_p=\sqrt{w^T\Sigma w}
]

For nonzero volatility:

[
MRC_i=\frac{(\Sigma w)_i}{\sigma_p}, \qquad CRC_i=w_i MRC_i
]

Component contributions must reconcile to total volatility within a scale-aware tolerance. Zero-volatility cases return an explicit degenerate status; undefined marginal contributions are not replaced with arbitrary values.

## 6. Optimization objective and costs

The baseline objective is the configured mean-variance objective:

[
\max_w \left[\mu^T w-\frac{\gamma}{2}w^T\Sigma w-C(w,w_0)\right]
]

The risk-aversion coefficient, expected-return units, covariance period and cost units must be validated as compatible. The cost term is candidate-dependent; subtracting one fixed transition-cost estimate from every candidate is prohibited because it cannot influence allocation.

A Stage 6.3 cost-model adapter will evaluate each candidate transition using the accepted ExecutionCostEngine and its reference prices, quantities and side. It returns a reconciled TransitionCostEstimate with aggregate and per-instrument costs. Unavailable/unmodeled components fail closed. Stage 6 realized ledger costs remain separate.

## 7. Solver architecture

The solver abstraction separates:
- validated problem construction;
- objective and candidate-cost evaluation;
- bounds and hard-constraint construction;
- initial state;
- numerical solver execution;
- convergence and residual diagnostics;
- independent post-solver evaluation by Stage 7.1;
- immutable result serialization.

The initial deterministic numerical solver is SciPy SLSQP. Solver status distinguishes OPTIMAL, ACCEPTABLE_CONVERGED, INFEASIBLE, ITERATION_LIMIT, NUMERICAL_FAILURE, INVALID_INPUT and SOLVER_FAILURE. A returned vector alone never establishes success. KKT/dual diagnostics are retained only where the solver exposes them; otherwise residual diagnostics are recorded.

All enabled hard Stage 7.1 rules must be represented in the solver or explicitly classified as unsupported before execution. No rule may be silently omitted. The non-convex MIN_POSITIONS constraint requires a documented deterministic active-set strategy or explicit solver failure when the configured search limit is exceeded; it must not be weakened into a soft penalty.

## 8. Account snapshot adapter

An immutable adapter will derive current weights and available cash from a valid Stage 6 AccountSnapshot. It rejects stale/indicative valuations, zero NAV, missing position market values, currency mismatches and future snapshots. Current weights are market value divided by NAV; available cash is distinct from reserved cash. The adapter records account ID, ledger sequence, configuration hash, dataset revisions and a deterministic snapshot identity. It does not mutate the account or ledger.

## 9. Implementation order

1. Typed return observations and alpha estimates; causal validation.
2. Complete-case return alignment and sample covariance.
3. Correlation, variance, PSD, symmetry and condition diagnostics.
4. Explicit diagonal loading/eigenvalue-floor regularization.
5. Independent portfolio variance, volatility and risk-contribution calculations.
6. AccountSnapshot and Stage 6.3 cost-model adapters.
7. Mean-variance objective and solver abstraction.
8. Stage 7.1 hard-constraint integration and independent post-solver validation.
9. Immutable OptimizationResult, serialization, mathematical/property/adversarial/integration tests.
10. Python 3.11–3.13 full regression and formal 7.2 acceptance report.

Stage 7.3 and Stage 8 remain deferred.
