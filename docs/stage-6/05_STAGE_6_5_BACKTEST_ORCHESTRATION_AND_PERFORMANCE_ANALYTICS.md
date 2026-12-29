# Stage 6.5 — Historical Backtest Orchestration and Performance Analytics

**Status:** IMPLEMENTATION VALIDATED — PR REVIEW AND STAGE 8 RE-CERTIFICATION PENDING  
**Owner:** Momentum Research Lab engineering  
**Dependencies:** Stage 3 canonical daily market data; Stage 4 event scheduler; Stage 5 strategy proposals; Stage 6.1 ledger; Stage 6.2 planner; Stage 6.3 cost model; Stage 6.4 OMS  
**Execution mode:** deterministic simulated spot execution only

## 1. Purpose and boundary

Stage 6.5 adds the missing historical backtest orchestration and report layer. Stage 4 remains accepted and unchanged in scope: it supplies deterministic event scheduling, replay and computation. Stage 5 remains the owner of feature and strategy decisions. Stage 6.1–6.4 remain the owners of account state, rebalance planning, execution costs and order/fill lifecycle.

The new runner composes these accepted contracts. It consumes validated Stage 5 `TargetPortfolioProposal` records and point-in-time Stage 3 evidence, asks the Stage 6 planner to produce orders, executes those orders through the Stage 6 OMS and ledger, and emits reproducible equity, trade and performance records.

It does **not** create strategy signals, replace feature calculations, mutate accepted historical data, introduce live exchange connectivity, or change allocation policy.

## 2. Inputs and provenance

A run requires an immutable `ExperimentManifest` and one `BacktestDay` for each daily UTC observation. Each day binds:

- the Stage 5 target proposal, run ID and strategy revision;
- source `BAR_CLOSE` events at the exact decision timestamp, pinned to the proposal's dataset revision;
- decision-close prices and strict decision-time valuation marks;
- execution-open prices at the proposal's exact eligible execution boundary;
- point-in-time instrument identities and metadata lookup;
- strict end-of-day valuation marks; and
- the deterministic Stage 6 execution configuration.

The runner verifies dataset, strategy, run, price and timestamp provenance before planning. It rejects duplicate/out-of-order observations, gaps in the required daily replay sequence, non-strict valuation, missing execution prices, mismatched identities, stale metadata, and any run that does not begin from a fresh empty simulated account.

The strategy receives only its Stage 5 decision and decision-time information. Execution-open references are consumed by the execution step after the proposal has been fixed; they are not inputs to feature or strategy calculation.

## 3. Daily state transition

For each observation, in order:

1. Schedule and process the pinned `BAR_CLOSE` evidence through the Stage 4 scheduler.
2. Confirm the scheduler has completed the exact proposal decision barrier.
3. Build a strict account snapshot at the decision timestamp.
4. Independently plan the target rebalance using the accepted Stage 6.2 planner, point-in-time prices, metadata and identities.
5. Build the execution batch using the accepted sizing and cost configuration.
6. Execute the batch through the accepted Stage 6.4 OMS and deterministic fill model. The OMS processes sells before its post-sell cash barrier and then sizes buys.
7. Require OMS-to-ledger reconciliation to pass.
8. Build a strict end-of-day account snapshot from explicit close marks.
9. Carry that snapshot forward as the next day's decision baseline.

The runner is single-use and fails closed on a partial run. It does not silently restart from a partially mutated ledger.

## 4. Same-timestamp next-open compatibility

Stage 5's canonical timing helper returns the first UTC daily open **at or after** decision availability. At an exact UTC boundary, decision availability and the next daily open may have the same timestamp; Stage 5 explicitly requires decision-before-open phase ordering. The prior Stage 6 planner, order-intent and OMS guards rejected equality, so the accepted Stage 5 timing contract could not be replayed end-to-end.

Stage 6.5 resolves this as a controlled additive compatibility correction:

- `RebalancePlan` and `ExecutionBatch` carry an explicit `same_timestamp_phase_ordered` marker.
- The planner sets it only when the proposal's eligible execution timestamp equals its decision timestamp and the proposal passes the existing exact-next-open check.
- The OMS accepts order creation at that same timestamp only when the execution batch carries that explicit marker. Direct order submission remains fail-closed by default.
- Same-boundary OMS event priorities are shifted without changing the sell-before-buy barrier: sell fills priority 1, buy-batch-ready priority 2, buy fills priority 3, and unfilled-order expiry priority 4. The source close decision is completed before the OMS batch is scheduled.
- Strictly later execution retains its previous plan and batch identity inputs: the new marker is omitted from canonical ID payloads when false, and the `OrderIntent` wire shape is unchanged.

This correction preserves Stage 1's next-bar-open timing instead of delaying fills by an artificial day or changing the strategy's decision timestamp.

## 5. Equity curve

The equity curve is derived only from strict `AccountSnapshot` records. It includes the initial NAV at the first strategy decision and one close mark per daily observation.

For NAV (V_t):

- Period return: (r_t = V_t / V_{t-1} - 1).
- Running high-water mark: (H_t = max_{0 leq i leq t} V_i).
- Drawdown: (D_t = V_t / H_t - 1).

Indicative/stale valuation, mixed accounts/currencies, duplicate timestamps, non-finite NAV, nonpositive initial NAV and an undefined return after NAV reaches zero are rejected.

## 6. Trade aggregation

Ledger `PURCHASE` and `SALE` transactions are grouped into long-only flat-to-flat instrument episodes using the Stage 6 weighted-average-cost ledger. Partial exits remain part of the same episode. Realized PnL is summed from ledger sale deltas, which already incorporate the accepted purchase cost basis and sale commission treatment.

A trade is CLOSED only when the instrument position returns to zero. Remaining positions are OPEN at the end of the replay. Open episodes are excluded from closed-trade win rate and profit factor. Ledger corrections are not silently netted into trades; a run containing corrections requires independent resolution and is rejected by the aggregator.

## 7. Performance metric conventions

Metric assumptions are explicit in `PerformanceMetricConfig`: periods per year, annual risk-free rate and annual target return. The daily crypto baseline uses 365 periods per year; risk-free and target rates are inputs, not inferred from data.

- Total return: (V_T/V_0 - 1).
- Annualized return: ((V_T/V_0)^{365 cdot 1	ext{ day}/Delta t}-1), using actual elapsed nanoseconds and the configured annualization count.
- Annualized volatility: sample standard deviation of periodic returns multiplied by (sqrt{N}).
- Sharpe: mean daily risk-free-adjusted return divided by sample daily volatility, multiplied by (sqrt{N}).
- Sortino: mean daily return in excess of the configured compounded daily target divided by downside deviation relative to that target, multiplied by (sqrt{N}).
- Maximum drawdown: minimum (negative) equity-curve drawdown.
- Calmar: annualized return divided by absolute maximum drawdown; undefined when no drawdown exists.
- Win rate: winning CLOSED trade episodes / all CLOSED episodes.
- Gross profit and gross loss: sums of positive and absolute negative realized PnL for CLOSED episodes.
- Profit factor: gross profit / gross loss; undefined when gross loss is zero.
- Average win is positive; average loss is negative.
- Gross traded notional: sum of absolute fill quantity × fill price.
- Turnover ratio: gross traded notional / arithmetic mean NAV over the curve.
- Realized/unrealized PnL, total fees and average gross exposure are carried from strict account snapshots.

Undefined ratios are represented as `None`, never infinity or fabricated zero. The exact formulas and assumptions are recorded in each run's configuration and report.

## 8. Outputs and reproducibility

A `BacktestRunResult` contains the experiment manifest, per-day proposal/plan/batch results, strict account snapshots, equity curve, trade episodes, performance metrics, OMS orders/fills, complete ledger transactions and a canonical SHA-256 result digest.

The digest binds the manifest, daily execution outcomes, equity curve, trades, metrics, order/fill identities and final ledger sequence. Identical pinned inputs, code and configuration must produce identical results.

## 9. Exclusions and release conditions

- No live venue connectivity, exchange order submission or deployment permission.
- No look-ahead, future-open leakage into Stage 5 decisions, synthetic daily bars or silent mark carry-forward.
- No changes to the 28-day LONG/FLAT strategy, feature mathematics, accounting formulas, sizing policy or accepted Stage 1–7 behavior except the narrowly documented same-timestamp compatibility correction.
- Multi-timeframe behavior, research experiment registry, multiple-testing correction and walk-forward selection remain separate evidence gaps; Stage 6.5 does not claim to solve them.

Stage 6.5 acceptance requires the full Python 3.11/3.12/3.13 matrix, dedicated coverage gates, independent arithmetic fixtures, temporal/causality tests, accounting/OMS reconciliation, deterministic replay tests and a full-system 28-day LONG/FLAT backtest with evidence tied to the exact commit.


## 10. Validation record

Implementation and dedicated validation are complete on commit `0c9c23e398d48284e0e5d031ed17754d4fe17e10` (the validation run below checked this commit).

GitHub Actions run: `52545055493`.

- Python 3.11: passed.
- Python 3.12: passed.
- Python 3.13: passed.
- Full repository suite: 1,318 passed on each Python version.
- Dedicated Stage 6.5 suite: 105 passed on each Python version.
- Dedicated Stage 6.5 coverage: 98.62% (95% required).
- Existing Stage 4, Stage 5, Stage 5.4, and Stage 6.1–6.4 coverage gates passed.
- Ruff lint, Ruff formatting, and strict mypy passed on each Python version.

The end-to-end regression uses the original 28-day LONG/FLAT strategy: BTC transitions from LONG to FLAT while ETH remains LONG, the Stage 5 multi-instrument proposal is replayed through the Stage 6 planner, execution batch, OMS and ledger, and the report verifies a closed BTC trade, an open ETH episode, three simulated fills and successful daily OMS-to-ledger reconciliation.

This validation is branch-level evidence only. Stage 6.5 has not been merged, and Stage 8 certification has not yet been rerun against a release candidate containing this commit. No live trading or deployment authorization is implied.
