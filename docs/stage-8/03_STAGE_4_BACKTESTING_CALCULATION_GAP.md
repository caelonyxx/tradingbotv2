# Stage 8.1 — Stage 6.5 Backtest and Performance Analytics Integration Gap

**Classification:** INDETERMINATE — required verification target not present in this release candidate  
**Severity:** HIGH  
**Owning implementation:** Stage 6.5 — Historical Backtest Orchestration & Performance Analytics  
**Implementation PR:** [#38](https://github.com/caelonyxx/tradingbotv2/pull/38)  
**Validated implementation commit:** `88ac01a29ae53fb4bfa4a8934a088a20db583341`  
**Validation run:** [52546019072](https://github.com/caelonyxx/tradingbotv2/actions/runs/52546019072)  
**Release impact:** Stage 8 certification remains blocked until Stage 6.5 is integrated into this release candidate and Stage 8 is rerun.

## 1. Required contract

The authoritative Stage 8 specification §2.2 requires independent verification of:
- Return calculations and annualization.
- Equity-curve construction and drawdown.
- Position state transitions and flat-to-flat trade episodes.
- Cash accounting and strict portfolio valuation.
- Strategy signal application and entry/exit semantics.
- Trade aggregation and closed/open trade statistics.
- Performance metrics including volatility, Sharpe, Sortino, maximum drawdown, Calmar, win rate, profit factor, turnover, costs and exposure.

## 2. Correct ownership

Stage 4 is accepted and owns deterministic event scheduling, replay and numerical computation. It is not the portfolio backtest orchestration layer.

The missing portfolio backtest runner, equity curve, trade aggregation and performance metrics belong at the Stage 5/6 integration boundary. This was implemented as a separately scoped Stage 6.5 extension; accepted Stage 4 and Stage 5 strategy behavior were not rewritten.

## 3. Stage 6.5 implementation and independent validation

Draft PR #38 adds:
- Deterministic daily replay of immutable Stage 5 target proposals.
- Pinned BAR_CLOSE evidence, decision-close prices, next-open execution prices and strict point-in-time valuation marks.
- Composition through the accepted Stage 6 planner, execution batch, OMS and ledger.
- Strict equity curve, flat-to-flat long trade aggregation and documented performance metrics.
- Canonical result digest binding the manifest, daily outcomes, curve, trades, metrics, orders, fills and ledger.
- Explicit same-timestamp next-open compatibility; the OMS event-priority offset is isolated to explicitly marked same-timestamp batches, leaving ordinary next-open priorities unchanged.

Validation on the implementation commit:
- Python 3.11, 3.12 and 3.13 all passed.
- Full repository suite: 1,319 passed per version.
- Dedicated Stage 6.5 suite: 105 passed per version.
- Stage 6.5 coverage: 98.62% against a 95% gate.
- Existing Stage 4–7 coverage gates, Ruff lint/format and strict mypy passed.

The end-to-end regression replays the original 28-day LONG/FLAT strategy across a BTC LONG-to-FLAT rotation while ETH remains LONG. It verifies simulated fills, closed/open trade episodes and OMS-to-ledger reconciliation.

## 4. Release-candidate status

Stage 6.5 is implemented and independently validated, but PR #38 remains draft/unmerged and its branch is not part of the Stage 8.6 release-candidate branch. The Stage 8.6 validated commit therefore still lacks these required calculation surfaces.

This finding is **INDETERMINATE / HIGH for the current release candidate**, not a claim that the subsystem is absent from the repository entirely and not a claim that the Stage 6.5 implementation has failed.

## 5. Required closure

1. Complete review and approved integration of PR #38.
2. Confirm the exact integrated release-candidate commit contains the Stage 6.5 modules and tests.
3. Rerun Stage 8.1–8.6 against that exact commit, including independent equity, trade and performance calculations.
4. Keep the release blocked if any required evidence is stale, missing or fails.

A green Stage 6.5 matrix does not itself certify the Stage 8 release candidate. No fabricated backtest result, inferred legacy parity or live-trading authorization is permitted.
