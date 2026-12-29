# Stage 5 — Causality and Research Validity

## Decision-time information set

For an instrument and decision boundary (t), a feature may consume only completed canonical bars and feature dependencies whose `available_at_ns` is no later than the processing boundary. Feature computation time is separate from information availability.

For every feature:
[
F_t(E_{0:t}) = F_t(E_{0:t}, E'_{t+1:T})
]
Future perturbations must not change prior outputs.

## Rolling references

- Rolling price, volume, return and volatility features use contiguous completed daily observations only.
- The volume anomaly's reference sample is the 30 observations before the current bar.
- The volatility regime's reference sample is the 252 RV20 values before the current RV20.
- No full-sample mean, variance, quantile, winsorization, PCA, SVD or selection statistic is permitted in a decision-time feature.
- The 28-day momentum baseline uses the current close and exactly the close 28 daily intervals earlier.

## Instrument and metadata causality

The feature engine receives an immutable Stage 3 dataset revision and the PIT-eligible instrument metadata selected by the upstream query layer. Stage 5 features do not query current exchange membership or arbitrary storage. Future metadata revisions cannot rewrite an earlier feature result.

## Future-label boundary

No future-return label is part of FeatureContext or StrategyContext. Label construction is outside Stage 5 and requires a separately authorized subsystem.

## Required perturbation protocol

For each feature and strategy decision at (t):

1. Save outputs through (t).
2. Change all source observations strictly after (t).
3. Rebuild the deterministic event stream and recompute.
4. Compare outputs through (t) using the feature's declared tolerance.
5. Repeat with future volume, instrument metadata and dataset revisions.
6. Require exact categorical and signal equivalence.

## Research interpretation

A valid feature is a mathematically valid, causally available measurement. It is not evidence of alpha, profitability or a deployable trading edge. The descriptive regime library does not modify the reference momentum strategy.
