# Stage 8.1 — Stage 4 Backtesting and Performance Calculation Gap

**Classification:** INDETERMINATE — mandatory verification target unavailable  
**Severity:** HIGH  
**Owner:** Stage 4 / analytics architecture  
**Discovered during:** Stage 8.1 repository reconnaissance  
**Release impact:** Stage 8.1 cannot be marked fully accepted while the required calculations remain absent or untraceable.

## 1. Required contract

The authoritative Stage 8 specification §2.2 requires independent verification of the Stage 4 backtesting engine's:
- Return calculations.
- Equity-curve construction.
- Position state transitions.
- Cash accounting.
- Portfolio valuation.
- Strategy signal application.
- Entry and exit semantics.
- Trade aggregation.
- Performance metric calculations.

The Stage 1 quantitative specification also requires cumulative return, CAGR, arithmetic/geometric mean return, buy-and-hold benchmarks, annualized volatility, Sharpe, Sortino, maximum drawdown, drawdown duration, time underwater, downside deviation, trade statistics, turnover, costs, exposure, concentration and per-instrument contribution.

## 2. Observed implementation

The current source tree has:
- Stage 4 event, scheduler, journal/replay/checkpoint and numerical computation modules.
- Stage 5 simple/log return features, momentum, rolling high/drawdown, trend, volatility, volume and regime features.
- Stage 6 portfolio ledger, cost basis, NAV, position valuation, fill lifecycle and OMS.
- `portfolio/reporting.py`, which is a small immutable account-report projection, not a historical performance analytics engine.

The current package tree does not contain a dedicated backtest runner/equity-curve module, trade-aggregation subsystem, or portfolio performance-metrics subsystem. The original legacy backtester source revision is not present in the repository; Stage 5's completion report explicitly does not claim source-level legacy parity.

## 3. What can be verified now

The available equivalents are being verified in their actual owning stages:
- Simple/log returns and 28-day momentum through Stage 5 independent feature references.
- Position quantity, cost basis, cash, fees, realized/unrealized PnL and NAV through Stage 6 ledger and independent Decimal scenarios.
- Order/fill lifecycle and execution timing through Stage 6 OMS and planner contracts.
- Stage 4 event ordering and numerical operators through independent batch references.

These checks do not establish the existence or correctness of an absent equity-curve, trade-aggregation or performance-metrics implementation.

## 4. Required treatment

This is not permission to create new strategy or analytics functionality inside Stage 8. The Stage 8 mandate is independent verification, and its architectural restrictions prohibit unstructured changes to accepted Stages 1–7.

Therefore:
- No synthetic backtest runner or performance metrics are introduced as a Stage 8 workaround.
- No performance result is fabricated from account snapshots.
- No legacy source parity is claimed.
- The missing calculation surfaces are recorded as INDETERMINATE evidence, not PASS.
- The responsible subsystem must receive a separately authorized, controlled implementation or specification-resolution change before those calculations can be certified.

## 5. Acceptance consequence

The Stage 8.1 mathematical reference suite can pass for the calculations that exist. The full Stage 8.1 acceptance criterion “all critical formulas independently verified” remains unmet until every mandatory calculation above is either located and verified or explicitly resolved through an approved scope decision. A green CI run alone cannot close this discrepancy.
