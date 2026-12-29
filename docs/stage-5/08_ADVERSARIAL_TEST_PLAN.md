# Stage 5 — Adversarial Test Plan

## Numerical inputs

- NaN, positive and negative infinity.
- Decimal values that overflow or underflow float64.
- Zero and negative closes.
- Zero and negative quote volume.
- Constant volume causing zero sample deviation.
- Extreme return ratios and EWMA squared-return overflow.
- Operator snapshot with wrong type, version, parameters or state keys.

## Temporal and causal inputs

- Missing daily interval in the middle of a rolling window.
- Duplicate BAR_CLOSE event delivery.
- Future event injected before an earlier event.
- Source availability later than the processing timestamp.
- Future price and volume perturbations.
- Future instrument metadata and listing revisions.
- Dataset revision changes after a checkpoint.
- Same observation replayed after process restart.

## Dependency graph

- Missing dependency.
- Dependency version mismatch.
- Self-cycle and multi-node cycle.
- Dependency with mismatched instrument, venue, interval, observation time or dataset revision.
- WARMING_UP and MISSING_OBSERVATION propagation.
- Invalid dependency cannot become a valid category.

## Feature-specific edge cases

- Exactly 29 closes for 28D momentum.
- Exactly 30 prior log-volume observations before current anomaly.
- Exactly 252 prior RV20 values before volatility regime.
- Even-sized median interpolation.
- Current observation excluded from causal reference windows.
- Current close included in SMA and rolling high.
- Close above current-inclusive rolling high rejected.
- EWMA seed equals arithmetic mean of the first 30 squared returns.
- First post-seed EWMA return applies the recurrence exactly once.

## Reproducibility

- Snapshot/restore at warm-up, first valid output and mature state.
- Repeated computation with identical event and dataset revision.
- Instrument order permutation.
- Cache hit versus cache miss.
- Canonical serialization and digest stability.
- Future perturbation leaves all earlier feature and decision results unchanged.

No adversarial test is allowed to relax the declared numerical tolerance or convert invalidity to a default value.
