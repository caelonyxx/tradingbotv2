# Stage 6.3 — Transaction Cost and Execution Price Framework

**Status:** ACCEPTED AND MERGED — PR #26; post-merge main CI passed  
**Stage:** 06  
**Chunk:** 6.3  
**Authority:** Stage 6 Portfolio Accounting & Execution Simulation specification

## 1. Scope and ownership

Chunk 6.3 provides deterministic, decomposed per-fill execution-cost assumptions and attribution. It does not place orders, create fills, or mutate cash, inventory, cost basis, PnL or NAV. Commission is calculated only for a positive executed fill quantity. Rejected and unfilled orders do not incur commission.

The cost framework is separate from the Stage 6.1 ledger. Stage 6.4 will use the cost engine when it creates simulated fills and will book the resulting commission exactly once through the ledger.

## 2. Cost status semantics

A cost component must distinguish these states:

| Status | Meaning | Amount |
|---|---|---|
| ZERO | Explicitly modeled zero rate/cost | Decimal zero |
| NOT_APPLICABLE | Component does not apply to the account model | Decimal zero |
| UNAVAILABLE | Required observation is absent | None |
| UNMODELED | No model is enabled or supported | None |
| ESTIMATED | Explicit deterministic assumption/model was applied | Finite Decimal |

Unavailable and unmodeled components are never represented as measured zero.

## 3. Basis-point convention and scenarios

`1 bp = 0.0001`. A configured basis-point value is explicitly per executed side and applied to executed notional. The default baseline is 10 bps commission and 5 bps adverse slippage per side.

Named research scenarios are:

| Scenario | Commission per side | Slippage per side |
|---|---:|---:|
| LOW_COST | 5 bps | 2 bps |
| BASELINE | 10 bps | 5 bps |
| HIGH_COST | 20 bps | 10 bps |
| STRESS | 30 bps | 20 bps |

These are configurable research assumptions, not a current exchange fee schedule or prediction of market conditions. `ExecutionCostScenario.manifest_parameters` records the selected scenario and exact per-side parameters for `ExperimentManifest.configuration_parameters`; its SHA-256 configuration identity is carried into cost terms and reports.

## 4. Commission

For each positive fill:

`commission = abs(fill_quantity × fill_price) × commission_bps / 10,000`

Commission is calculated on the final simulated fill price, in the USDT quote currency for the initial profile. Each partial fill receives its own commission calculation. A zero-basis-point configuration is reported as ZERO, not unavailable.

## 5. Adverse price adjustments

The baseline fixed slippage model uses the exact next-open reference:

- BUY: `fill_price = reference_price × (1 + slippage_bps / 10,000)`
- SELL: `fill_price = reference_price × (1 − slippage_bps / 10,000)`

All authoritative calculations use Decimal and a scoped 34-digit context. The adjustment is applied once. Commission is separate from the fill-price adjustment.

## 6. Spread and market impact

Daily OHLCV does not contain bid/ask quotes. The baseline spread model therefore returns UNAVAILABLE with no fabricated amount. It does not infer spread from the candle high-low range.

The baseline market-impact model returns UNMODELED with no fabricated amount. Daily volume is not used to claim opening depth, queue position, or measured impact. Future spread/impact models must provide explicit inputs and model identity.

Funding and borrow are NOT_APPLICABLE to the initial long-only, unleveraged spot account. Opportunity cost is UNAVAILABLE unless unfilled quantity and a valid later evaluation price are supplied; it is then reported separately from executed trading cost.

## 7. Price composition and attribution

Enabled spread, slippage and market-impact rates are composed into the fill-price adjustment:

`fill_price = reference_price × (1 + side_sign × total_adverse_rate)`

Only explicitly modeled components contribute to the rate. Unavailable and unmodeled components contribute no fabricated rate.

For decision reference (P_d), next-open reference (P_o), fill price (P_f), quantity (Q), and side sign (d) (BUY +1, SELL −1):

- Price shortfall: `Q × d × (P_f − P_d)`
- Market movement: `Q × d × (P_o − P_d)`
- Execution friction: `Q × d × (P_f − P_o)`
- Price shortfall = market movement + execution friction.
- Total attributed shortfall = price shortfall + commission.

The cost report exposes spread, slippage and impact as execution-friction subcomponents. They are not added a second time to total attributed cost. Commission is added exactly once.

## 8. ExecutionCostReport

Each report is immutable and fill-scoped. It retains order/fill/instrument identity, side, filled quantity, decision/open/fill prices, quote currency, commission amount/rate/status, spread status/cost, slippage status/rate/cost, impact status/cost, market movement, execution friction, implementation shortfall, total attributed cost, cost-model identity/version and scenario identity/hash. Optional opportunity-cost attribution is separate; funding and borrow remain explicitly not applicable.

The validator enforces status/amount consistency, implementation-shortfall decomposition and the no-double-counting identity. A report cannot be created without a positive fill quantity and modeled commission amount/rate.

## 9. Validation and acceptance

Tests cover:

- Basis-point conversion and exact Decimal arithmetic.
- BUY/SELL adverse slippage and positive fill prices.
- Per-fill and multiple-fill commission.
- Zero commission/slippage configuration.
- Unavailable spread and unmodeled market impact.
- Estimated spread/impact composition with explicit models.
- No double counting and market-movement decomposition.
- Opportunity-cost availability and signed benefit/cost.
- Stress scenario reproducibility and manifest parameter recording.
- Cost-status consistency and invalid model outputs.

Acceptance requires the dedicated **95% cost-model coverage gate**, full Python 3.11/3.12/3.13 CI matrix, Ruff lint/format, strict mypy and all cost attribution identities. Stage 6.3 does not implement OMS state transitions or fill generation; those remain in Chunk 6.4.


## 10. Acceptance evidence

- Full repository test suite: **1,054 passed** on Python 3.11, 3.12 and 3.13.
- Dedicated cost-model coverage gate: **99.58%** on all three Python versions, above the required 95%.
- Ruff lint and Ruff formatting checks passed.
- Strict mypy passed.
- Exact scenario identity and per-side parameters are persisted through the optional additive `ExperimentManifest.configuration_parameters` field and repeated in cost terms/reports with a SHA-256 scenario configuration hash.
- The cost report is per-fill, immutable and validated against the price-shortfall decomposition and commission uniqueness identity.
- CI run: `52457329869` (Python 3.11/3.12/3.13 matrix).
- PR #26 merged with commit `ab65be19a6014e627ce778205e951cb93ae502ba`.
- Post-merge main CI run `52458057229` passed on Python 3.11, 3.12 and 3.13.
- Chunk 6.4 will connect these models to simulated fill generation and the Stage 6.1 ledger; this chunk itself does not generate fills or mutate account state.
