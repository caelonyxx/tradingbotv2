# Stage 6.3 — Transaction Cost and Execution Price Framework

**Status:** Implementation in progress  
**Stage:** 06  
**Chunk:** 6.3  
**Authority:** Stage 6 Portfolio Accounting & Execution Simulation specification

## 1. Purpose and ownership

Chunk 6.3 provides decomposed, deterministic execution-cost assumptions and attribution. It is used by Stage 6.2 cash scaling to estimate affordability and will be consumed by Stage 6.4 fill simulation to create per-fill reports.

The framework separates:

1. Commission.
2. Spread.
3. Slippage.
4. Market impact.
5. Opportunity cost.
6. Funding.
7. Borrow.

Commission is a separate cash fee and is never included in the fill-price adjustment. Spread, slippage and impact are price adjustments only when a model has an explicit valid assumption. The price adjustment is applied once.

## 2. Cost status semantics

Every component distinguishes:

- `ZERO`: measured/configured zero under the selected model.
- `NOT_APPLICABLE`: not relevant to the baseline spot account.
- `UNAVAILABLE`: required observations are not available.
- `UNMODELED`: no model has been approved.
- `ESTIMATED`: a configured or derived simulation estimate is present.

The baseline reports spread as `UNAVAILABLE` when bid/ask observations are absent and market impact as `UNMODELED`. Neither is reported as measured zero. Funding and borrow are `NOT_APPLICABLE` for the initial unleveraged long-only spot account.

Daily OHLCV high-low range is not treated as bid-ask spread. Daily volume is not treated as opening depth or an observed market-impact measurement.

## 3. Basis-point convention

[
1bp=0.0001,qquad r=rac{bps}{10,000}
]

All baseline commission and slippage assumptions are explicitly **per executed side and per executed notional**:

- Commission: 10 bps per side.
- Adverse slippage: 5 bps per side.
- Explicit spread: unavailable without genuine bid/ask data.
- Market impact: unmodeled baseline.

Commission is charged only on executed fill quantity and fill price. Rejected orders and unfilled/canceled remainder incur no commission. Multiple partial fills incur commission per fill.

## 4. Price composition

For a reference price (P_{ref}), side sign (d) ((+1) BUY, (-1) SELL), and modeled adverse rate (r):

[
P_{fill}=P_{ref}(1+d	imes r)
]

The baseline includes only configured slippage in (r). Future spread and impact models may contribute only when their inputs and semantics are explicit. Unavailable/unmodeled components do not contribute a fabricated rate.

Commission is calculated separately:

[
Fee=|Q P_{fill}|rac{f_{bps}}{10,000}
]

The Stage 6.2 buy-affordability path now uses this decomposed engine to calculate both adjusted fill price and fee, then re-computes terms after quantity scaling. It does not subtract commission a second time from cash.

## 5. Implementation shortfall

The benchmark semantics are explicit:

- Decision reference: completed close (t).
- Execution benchmark: open (t+1).
- Fill: adjusted simulated execution price.

For side sign (d):

[
IS_{price}=Qd(P_{fill}-P_{decision})
]

[
IS_{market}=Qd(P_{open}-P_{decision})
]

[
IS_{execution}=Qd(P_{fill}-P_{open})
]

[
IS_{price}=IS_{market}+IS_{execution}
]

[
IS_{total}=IS_{price}+Fee
]

The report keeps market movement separate from execution friction. A market gap is not automatically execution failure. Total attributed cost includes price shortfall plus commission; the component statuses disclose any unavailable or unmodeled cost dimensions.

## 6. Opportunity cost and non-applicable components

Opportunity cost is reported separately for unfilled quantity. With no unfilled quantity it is `NOT_APPLICABLE`; with no evaluation benchmark it is `UNAVAILABLE`; with a supplied evaluation price it is explicitly `ESTIMATED` relative to the decision reference.

Funding and borrow are explicitly `NOT_APPLICABLE` in this spot-only baseline. They are not represented as observed zero-cost measurements.

## 7. Cost scenarios

The supported reproducible sensitivity scenarios are:

| Scenario | Commission per side | Slippage per side |
|---|---:|---:|
| Low-cost | 5 bps | 2 bps |
| Baseline | 10 bps | 5 bps |
| High-cost | 20 bps | 10 bps |
| Stress | 30 bps | 20 bps |

Each scenario provides a manifest record containing its identifier and exact parameters, plus a deterministic configuration hash. These are research assumptions, not venue fee schedules or predictions.

## 8. Tests and acceptance

Tests cover per-fill commission, buy/sell adverse slippage, unavailable spread, unmodeled market impact, no-double-count price composition, implementation-shortfall identity, market movement decomposition, opportunity-cost status, cost report serialization fields, and scenario reproducibility.

Acceptance requires a dedicated 95% execution-cost coverage gate, full Python 3.11/3.12/3.13 regression, Ruff lint/format and strict mypy. No actual exchange routing, liquidity claims, or measured market-impact claims are introduced.
