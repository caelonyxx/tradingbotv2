# Stage 8.1 — Mathematical and Numerical Verification

**Stage:** 8.1  
**Branch:** `stage-8/chunk-8.1-mathematical-verification`  
**Status:** IMPLEMENTED — CI validation pending  
**Authority:** Stage 8 specification §2

## 1. Verification design

The new `momentum_research_lab.verification.references` module contains primitive-only reference calculations. It deliberately imports no production feature, computation, portfolio, execution, covariance or risk helper. Its output is compared against accepted Stage 5 reference functions, Stage 4 stateful operators, Stage 6 Decimal accounting functions and Stage 7 risk calculations.

This is a second independent calculation path, not a wrapper around the implementation being checked. Existing Stage 5 feature differential tests remain part of the evidence chain: production features are checked against Stage 5 references, and Stage 8 independently re-derives those reference formulas.

## 2. Formula coverage

The reference layer covers all 18 Stage 5 feature families:

| Family | Independent definition |
|---|---|
| F01 | (C_t/C_{t-1}-1) |
| F02 | (ln(C_t/C_{t-1})) |
| F03 | (C_t/C_{t-N}-1), N ∈ {7, 14, 28, 56, 90} |
| F04 | Sample standard deviation (ddof=1) of N log returns |
| F05 | Daily realized volatility × (sqrt{365.25}) |
| F06 | Zero-mean EWMA variance, 30-return mean-square seed, decay 0.94 |
| F07 | Current-inclusive N-close arithmetic mean, N ∈ {20, 50, 100} |
| F08 | SMA20/SMA50 − 1 |
| F09 | UP/DOWN/FLAT from exact spread sign |
| F10 | (ln(1+V_t^{quote})) |
| F11 | N-observation arithmetic mean quote volume, N ∈ {20, 30, 60} |
| F12 | N-observation linearly interpolated median quote volume, N ∈ {20, 30, 60} |
| F13 | Current log quote volume standardized against the prior 30 observations only |
| F14 | Current-inclusive maximum high over 90 bars |
| F15 | Close / current-inclusive 90-bar high − 1 |
| F16 | Current RV20 compared with median of the prior 252 RV20 values |
| F17 | Exact Decimal 28-day momentum sign: POSITIVE or NON_POSITIVE |
| F18 | Trend × volatility × momentum categorical product |

The feature catalog registers 32 parameterized feature instances implementing these 18 families. Warm-up, gap reset, validity and availability remain governed by the accepted Stage 5 feature contracts and existing feature integration tests.

## 3. Stage 4 numerical verification

The Stage 8.1 tests compare:
- Welford expanding mean and sample variance against two-pass batch statistics.
- Rolling mean and rolling sample variance against direct current-window calculations.
- Pair-aligned rolling covariance against a direct centered cross-product.
- Exact rolling median against the order-statistic median.
- Rolling minimum/maximum against direct extrema.
- Zero-mean EWMA variance against its scalar recurrence.

Existing Stage 4 property/adversarial tests remain mandatory and continue to cover snapshots, invalid-input policies, timestamps, reset behavior, large offsets, degenerate windows and numerical failure paths.

## 4. Stage 6 accounting verification

The independent Decimal model recomputes:
- Purchase quantity, fee-inclusive weighted-average cost basis and average cost.
- Partial-sale cost-basis release and net realized PnL after fee.
- NAV as total cash plus marked inventory value.

The controlled reference sequence buys 2 units at 100 with fee 2, buys 1 at 110 with fee 1, then sells 1 at 120 with fee 1. At a mark of 115, the independently derived account NAV is 10,036 from 9,806 cash plus 230 inventory value. Exact Decimal equality is required.

The Stage 6.1 ledger remains the only production state mutator. These checks use pure accounting projections and do not alter any ledger or historical record.

## 5. Stage 7 portfolio verification

Independent checks cover:
- Sample covariance from a two-pass centered cross-product, including singular and ill-conditioned cases.
- Portfolio variance, volatility, marginal risk contributions and component risk contributions.
- Component-risk reconciliation to total volatility.
- Gross, net and group exposure; maximum single-instrument concentration; L1 turnover.
- Per-instrument liquidity notional and post-transition cash feasibility.
- Long-only equal-weight allocation with explicit zero weights for invalid and non-LONG states.
- Solver feasibility and deterministic Stage 7.3 risk-governor approval/rejection contracts.

The existing Stage 7 covariance-estimator and independent-risk suites remain in the full regression run. Stage 8 references do not call the production optimizer or risk calculator to generate expected values.

## 6. Numerical policy

- Decimal accounting and discrete categorical/sign results are compared exactly.
- Stage 5 float64 feature parity uses the accepted relative tolerance (10^{-12}), absolute tolerance (10^{-14}).
- Stage 4 and Stage 7 comparisons use explicit tight tolerances in each test; no broad tolerance is used to mask a discrepancy.
- Stress fixtures include very small and large values, cancellation, overflow, underflow, NaN/infinity, near-zero denominators, singular and ill-conditioned covariance matrices. Variance at (10^{-400}) underflows to zero in float64; this is explicitly recorded as below the accepted absolute tolerance (10^{-14}), not misrepresented as an exact mathematical zero.
- Invalid, non-finite, singular or degenerate cases must produce explicit failure/undefined outcomes. They are not silently converted to zero.

## 7. Acceptance evidence

The Stage 8.1 gate is:
- Independent reference suite passes.
- Existing Stage 4–7 regression tests remain unchanged and pass.
- Stage 5 feature formulas and accepted strategy sign semantics reconcile.
- Stage 6 Decimal cost-basis and NAV reference scenarios reconcile exactly.
- Stage 7 covariance/risk metrics reconcile independently.
- Python 3.11, 3.12 and 3.13 full test matrices pass.
- Existing coverage gates, new Stage 8.1 reference coverage gate, Ruff lint/format and strict mypy pass.

The Stage 6.5 backtesting/equity-curve/trade-aggregation/performance-metrics implementation has been separately delivered and independently validated in draft PR #38 (commit `88ac01a29ae53fb4bfa4a8934a088a20db583341`; run `52546019072`; 1,319 full-suite tests and 105 dedicated tests per Python version; 98.62% coverage). It is not yet integrated into this Stage 8 release-candidate branch. See `03_STAGE_4_BACKTESTING_CALCULATION_GAP.md` for corrected ownership and closure requirements. Full Stage 8.1 acceptance remains withheld until integration and a fresh independent Stage 8 run.
