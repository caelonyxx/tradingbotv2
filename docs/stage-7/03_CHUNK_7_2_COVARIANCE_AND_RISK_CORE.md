# Stage 7.2 — Covariance and Risk Core (Implementation Progress)

**Status:** IN PROGRESS — this report is not a chunk acceptance report.

## Scope implemented in this change

- Adjusted price observations produce simple or logarithmic returns under an explicit convention.
- Return estimation requires stable period indices and does not bridge missing periods.
- Price observations retain instrument identity, observation time, logical availability time, and source-revision identity.
- Typed return observations retain instrument identity, observation time, logical availability time, and finite return values.
- Covariance estimation uses an explicit lookback interval and decision-time cutoff.
- The baseline estimator is sample covariance with denominator \(T-1\).
- Instrument ordering is canonical and explicit.
- The supported missing-data policy is complete-case alignment. No forward-fill, interpolation, or synthetic observations are introduced.
- Simple and logarithmic return conventions are named explicitly by the caller; the estimator does not convert between them.
- Annualization is explicit and multiplies covariance by the configured periods-per-year factor.
- Covariance diagnostics include sample count, per-instrument counts, symmetry, eigenvalue bounds, PSD status, and condition number.
- Diagonal loading is an explicit, recorded operation. Materially indefinite matrices are rejected rather than silently repaired.
- Portfolio variance, volatility, marginal contribution to volatility, and component contribution to volatility are independently callable from immutable matrix/weight inputs.
- Zero-volatility portfolios represent marginal contributions as undefined (None) and component contributions as zero.
- A typed expected-return contract now preserves model identity, feature-result lineage, validity, signal and availability timestamps, return convention, and horizon.
- Alpha alignment requires an exact instrument-universe match with the covariance estimate and rejects invalid, future, unavailable, convention-mismatched, or horizon-mismatched estimates.
- Annualized covariance requires expected returns expressed over the configured annualization horizon; period covariance requires one-period expected returns.

## Numerical definitions

For aligned returns \(R\in\mathbb{R}^{T\times N}\), the sample covariance is:

\[
\Sigma_{ij}=\frac{1}{T-1}\sum_{t=1}^{T}(R_{ti}-\bar R_i)(R_{tj}-\bar R_j)
\]

When annualization is explicitly enabled:

\[
\Sigma_{annual}=A\Sigma_{period}
\]

where \(A\) is the configured number of periods per year.

Portfolio variance and volatility are:

\[
\sigma_p^2=w^T\Sigma w,\qquad \sigma_p=\sqrt{w^T\Sigma w}
\]

For nonzero volatility:

\[
MRC_i=\frac{(\Sigma w)_i}{\sigma_p},\qquad CRC_i=w_iMRC_i
\]

The implementation verifies \(\sum_i CRC_i=\sigma_p\) within the configured scale-aware tolerance.

## Tests added

- Independent sample covariance reference values.
- Explicit annualization scaling.
- Complete-case alignment and missing-row exclusion.
- Insufficient observations.
- Future availability rejection.
- Duplicate timestamp rejection.
- Canonical instrument ordering.
- Explicit return convention validation.
- Constant-series zero variance and undefined correlation.
- Diagonal loading provenance and invalid loading.
- Independent portfolio variance/volatility reference.
- Risk contribution reconciliation.
- Zero-volatility behavior.
- Non-finite weights, nonsymmetric/indefinite covariance, and dimension mismatch.

## Remaining Stage 7.2 work

This implementation is deliberately not labelled complete. The following mandatory requirements remain:

1. Integration of the new typed alpha/feature-lineage contract with a concrete upstream expected-return producer and its snapshot identity.
2. Covariance estimator metadata integration with upstream dataset snapshots and complete lineage.
3. Solver abstraction and configured mean-variance objective.
4. Cost-aware transition objective using the accepted Stage 6.3 model without conflating estimates and realized costs.
5. Translation of the full Stage 7.1 constraint model into solver constraints without changing its semantics.
6. Solver status classification, convergence diagnostics, tolerances, and optional KKT/dual evidence.
7. Immutable optimization result and independent post-solver validation.
8. Adversarial, property-based, and integration tests for all remaining interfaces.
9. Stage 7.2 acceptance report after the complete gate passes.

No Stage 8 code is introduced. No live venue connection, order submission, credential handling, or Stage 6 ledger mutation is introduced.
