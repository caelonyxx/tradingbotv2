# Stage 8.1 — Mathematical and Numerical Verification Evidence Report

**Project:** Momentum Research Lab / TradingBotV2  
**Chunk:** 8.1 — Mathematical and Numerical Verification  
**Tested commit:** `0b3b72126eee26ed7dffb8d9f71bcb63df7ac018`  
**CI run:** [52490304640](https://github.com/caelonyxx/tradingbotv2/actions/runs/52490304640)  
**Status:** PARTIAL — implemented calculation surfaces verified; Stage 6.5 is validated separately but not integrated into this release candidate  
**Release impact:** Stage 8.1 is not formally accepted; full Stage 8 certification remains blocked by the documented HIGH-severity gap.

## 1. Automated validation

The latest tested commit completed the required CI matrix successfully:

| Quality gate | Python 3.11 | Python 3.12 | Python 3.13 |
|---|---:|---:|---:|
| Full repository test suite | PASS — 1,385 passed | PASS — 1,385 passed | PASS — 1,385 passed |
| Stage 8.1 independent-reference suite | PASS — 33 passed | PASS — 33 passed | PASS — 33 passed |
| Stage 8.1 reference-module coverage | 97.01% | 97.01% | 97.01% |
| Existing Stage 4–7 coverage gates | PASS | PASS | PASS |
| Ruff lint | PASS | PASS | PASS |
| Ruff formatting | PASS | PASS | PASS |
| Strict mypy | PASS | PASS | PASS |

The Stage 8.1 coverage gate is set at 95%; the measured coverage is 97.01% (180 statements, 5 missed; 88 branches, 3 partial). No existing coverage threshold was reduced.

## 2. Verified mathematical surfaces

### Stage 5

The independent reference suite re-derives all 18 feature-family definitions and checks the existing Stage 5 reference layer. It covers:
- Simple and logarithmic returns.
- All five momentum windows.
- Realized and annualized volatility, and the fixed-seed zero-mean EWMA.
- SMA, spread and trend state.
- Quote-volume transform, mean, median and causal z-score.
- Rolling high and drawdown.
- Prior-252 median volatility regime, exact-sign momentum regime and combined market state.

The original 28-day strategy definition is unchanged. Existing Stage 5 feature integration, warm-up, missing-data, gap-reset, validity, lineage and D-042 tests remain in the full suite.

### Stage 4 numerical operators

Independent batch calculations reconcile Welford mean/sample variance, rolling mean/variance/covariance, EWMA variance, rolling median and rolling extrema. Stress tests cover large offsets, small magnitudes, cancellation, overflow, underflow, non-finite values and degenerate windows.

### Stage 6 accounting

A separate Decimal reference model reconciles fee-inclusive weighted-average cost basis, partial-sale cost release, realized PnL, remaining inventory, marked inventory value and NAV. A controlled fill sequence is applied to the real ledger and checked against the independent model and ledger reconciliation routine. The exact closed-position result is 10,005.9 from 10,000 initial cash, after 4.1 total fees and 5.9 realized PnL.

Trade reversals into short inventory are not supported by the accepted long-only ledger contract; they are not silently simulated.

### Stage 7 portfolio

Independent calculations verify sample covariance, portfolio variance/volatility, marginal and component risk contributions, component-risk reconciliation, gross/net/group exposure, instrument concentration, L1 turnover, liquidity notional, post-transition cash feasibility, long-only allocation and invalid/FLAT zero-weight precedence. Existing Stage 7.3 independent risk-validation approval/rejection tests remain mandatory.

## 3. Numerical stress findings

- Float64 sample variance at scale (10^{-300}) remains representable and is checked against an independent reference.
- Variance at scale (10^{-400}) underflows to zero in float64. The fixture records this as a representational limit below the accepted absolute tolerance (10^{-14}), not as an exact mathematical zero.
- Large-offset accumulation and cancellation cases remain finite and reconcile.
- Overflowing simple-return and covariance/risk calculations are rejected as non-finite rather than accepted as valid outputs.
- NaN and infinity inputs are rejected.
- Singular covariance produces an explicit zero-volatility/undefined-contribution result; ill-conditioned covariance remains finite in the controlled reference case.
- Near-zero positive prices use a stable difference-of-logs reference for logarithmic return.

No broad tolerance was introduced to mask a discrepancy.

## 4. Mandatory unresolved gap

Stage 6.5 now provides the historical backtest runner, equity curve, trade aggregation and performance metrics, and its independent validation matrix passed in draft PR #38 (implementation commit `88ac01a29ae53fb4bfa4a8934a088a20db583341`; run `52546019072`). The original legacy backtester source revision remains absent, and Stage 5 does not claim source-level legacy parity.

The current Stage 8.6 release-candidate branch does not yet include the Stage 6.5 implementation. The release gap is therefore recorded in [03_STAGE_4_BACKTESTING_CALCULATION_GAP.md](03_STAGE_4_BACKTESTING_CALCULATION_GAP.md) as **INDETERMINATE / HIGH severity for this release candidate**. This is not a Stage 6.5 test failure; it requires integration followed by a fresh independent Stage 8 run.

## 5. Decision

**PARTIAL — implemented Stage 4–7 calculation surfaces independently verified; full Stage 8.1 acceptance withheld.**

The Stage 8.1 implementation and automated evidence are complete for the calculations that exist. The missing mandatory Stage 4 surfaces remain an explicit blocker to full mathematical acceptance and final release certification. The next sequential chunk, 8.2 temporal integrity, may proceed on the existing components while carrying this blocker forward; it cannot close or downgrade the Stage 4 gap.
