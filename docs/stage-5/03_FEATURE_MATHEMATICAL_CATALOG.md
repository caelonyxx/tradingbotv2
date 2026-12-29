# Stage 5.3 — Quantitative Feature Mathematical Catalog

**Status:** ACCEPTED — 18 specified feature families implemented with parameterized registrations; Python 3.11/3.12/3.13 quality gates passed on 2026-12-29.

All calculations consume canonical completed UTC daily bars. Prices and volumes are converted from validated Decimal values to float64 only at the feature boundary. Every stateful window requires contiguous daily observations and resets after an invalid or missing input.

## Feature definitions

| ID | Formula | Warm-up | Output unit |
|---|---|---:|---|
| `price.simple_return.1d` | (C_t/C_{t-1}-1) | 2 closes | decimal return |
| `price.log_return.1d` | (ln C_t-ln C_{t-1}) | 2 closes | log return |
| `momentum.close_return.Nd` | (C_t/C_{t-N}-1), N = 7, 14, 28, 56, 90 | N+1 closes | decimal return |
| `volatility.realized_log_return.Nd` | Sample standard deviation, ddof=1, of N daily log returns; N = 20, 30, 60 | N+1 closes | daily volatility |
| `volatility.realized_annualized.Nd` | (RV_N\sqrt{365.25}), N = 20, 30, 60 | N+1 closes | annualized volatility |
| `volatility.ewma_zero_mean.0_94` | (h_t=.94h_{t-1}+.06r_t^2), (h_{30}=\frac1{30}\sum_{j=1}^{30}r_j^2) | 31 closes | daily volatility |
| `trend.sma.close.Nd` | Mean of current-inclusive N closes; N = 20, 50, 100 | N closes | quote/base price |
| `trend.sma_spread.20_50` | (SMA_{20}/SMA_{50}-1) | 50 closes | decimal spread |
| `regime.trend.20_50` | UP if spread > 0; DOWN if < 0; FLAT otherwise | 50 closes | category |
| `volume.quote_log.1d` | (ln(1+V_t^{quote})) | 1 bar | log quote volume |
| `volume.quote_mean.Nd` | Mean of N quote-volume observations; N = 20, 30, 60 | N bars | quote currency |
| `volume.quote_median.Nd` | Stage 4 exact q=0.5 quantile; N = 20, 30, 60 | N bars | quote currency |
| `volume.quote_log_zscore.30d` | ((X_t-\mu_{t-30:t-1})/s_{t-30:t-1}), (X=\ln(1+V^{quote})), sample sd | 31 bars | z-score |
| `price.high.rolling_max.90d` | (max(H_t,\ldots,H_{t-89})) | 90 bars | quote/base price |
| `drawdown.close_from_rolling_high.90d` | (C_t/H_t^{90}-1) | 90 bars | decimal drawdown |
| `regime.volatility.rv20_vs_prior252_median` | HIGH if current RV20 > median of the previous 252 RV20 values; NORMAL otherwise | 273 closes | category |
| `regime.momentum.28` | POSITIVE iff exact Decimal 28D momentum > 0 | 29 closes | category |
| `regime.market_state.daily` | Trend × volatility × momentum categorical product | 273 closes | category |

## Validity and availability

The common validity statuses are WARMING_UP, VALID, INVALID_INPUT, MISSING_OBSERVATION, STALE_INPUT, DEPENDENCY_INVALID, NUMERICALLY_UNSTABLE and UNAVAILABLE.

- WARMING_UP never means zero, FLAT, NORMAL or another default category.
- The quote-volume z-score uses the previous 30 log-volume observations only; the current observation is added after its score is calculated.
- The volatility regime uses the previous 252 RV20 values only; the current RV20 is compared before it is added to the rolling reference.
- The combined descriptive state is invalid if any required regime is invalid.
- All feature availability timestamps are at least the maximum availability of their direct and historical dependencies.

## Numerical parity

Reference functions are implemented separately under `features/references/`. Rolling means, sample variance, quantiles and extrema delegate to Stage 4 operators. The baseline tolerance profile is relative (10^{-12}), absolute (10^{-14}); categorical outputs and exact Decimal momentum signs use exact comparisons.

No feature in this catalog is a claim of predictive profitability. Regime outputs are descriptive and do not alter the 28-day baseline strategy.


## Verification contract

The catalog's independent reference implementations are maintained under `features/references/`. Acceptance requires direct-formula differential tests, explicit first-valid-index assertions, invalid-input and gap-reset tests, snapshot restoration, and future-observation perturbation checks. No feature is accepted solely because its implementation returns finite values.


## Numerical dependency profile

The Stage 5 runtime dependency profile declares NumPy and SciPy explicitly. Feature definitions continue to use the Stage 4 operator contracts where specified; adding SciPy does not authorize replacing those operators or changing the mathematical conventions documented above.
