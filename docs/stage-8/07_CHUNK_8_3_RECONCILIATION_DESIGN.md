# Stage 8.3 — Cross-Stage Reconciliation and Accounting Invariants

**Stage:** 8.3  
**Branch:** `stage-8/chunk-8.3-cross-stage-reconciliation`  
**Status:** Integrated into the Stage 8.6 final verification chain; validation pending  
**Authority:** Stage 8 specification §4

## 1. Reconciliation boundary

The verifier consumes immutable snapshots and never mutates the ledger, OMS, portfolio proposal, optimization result, risk report or historical data.

The available chain has these verified links:
1. Stage 5 decisions feed Stage 7 eligibility through `build_instrument_eligibility`; source decision and feature-result IDs are retained.
2. Stage 7.2 optimization produces an immutable result tied to its problem snapshot.
3. Stage 7.3 risk validation independently references and validates that optimization result.
4. Stage 5 `TargetPortfolioProposal` feeds Stage 6 `RebalancePlanner`; the plan retains the proposal ID, decision boundary, eligible execution boundary and dataset revision.
5. Stage 6 OMS fills reconcile to Stage 6 ledger fill IDs and inventory; the ledger journal reconciles cash, fees, realized PnL, inventory and cost basis.
6. Ledger state and marked account snapshots reconcile NAV, cash, inventory value, realized PnL, unrealized PnL and fees.

## 2. Accounting invariant registry

Each immutable definition contains:
- Stable unique invariant ID.
- Subsystem and mathematical/logical formula.
- Exact Decimal tolerance for accounting invariants.
- Severity.
- Validator key and deterministic diagnostic policy.

Results are PASS, FAIL or INDETERMINATE. Missing evidence is never interpreted as zero or PASS. The registry is versioned and canonically ordered.

Core invariants:
- Journal cash conservation.
- Journal inventory conservation by instrument.
- Journal cost-basis conservation by instrument.
- Journal fee conservation.
- Journal realized-PnL conservation.
- NAV equals cash plus marked inventory.
- Position valuation equals the sum of marked positions.
- Snapshot state identity with the ledger and account.
- OMS fill IDs/digests reconcile exactly to ledger-applied fills.
- OMS cumulative filled quantity reconciles to fill records.
- Stage 5 decision provenance reconciles to Stage 7 eligibility.
- Stage 7 problem/result/risk-validation lineage reconciles by immutable IDs.
- Stage 5 proposal reconciles to Stage 6 rebalance plan.
- Stage 7 optimizer-to-Stage 6 execution linkage is explicitly checked.

## 3. Important integration gap

The current Stage 6 `RebalancePlanner` consumes Stage 5 `TargetPortfolioProposal`. Its `RebalancePlan` retains the Stage 5 `proposal_id`; the Stage 6 `OrderIntent` has proposal identity but no Stage 7 `optimization_id` or Stage 7.3 `validation_id`. The Stage 7 optimizer result and risk-validation report are not an input to the current planner.

Therefore the chain Stage 7 target allocation → Stage 6 simulated execution cannot be proven end-to-end. The reconciliation engine must report this link as INDETERMINATE (and fail if a rejected risk result is represented as executable) rather than infer that a Stage 5 proposal is the optimizer output. Closing this gap requires a separately approved integration design; Stage 8.3 will not silently change the accepted Stage 6 planner contract.

## 4. Target allocation versus actual holdings

Target weights are proposals, not positions. Actual holdings are derived only from ledger-applied fills and explicit valuation marks. Partial or incomplete fills can legitimately leave holdings different from targets. The report records target/actual differences as execution shortfall context, not as a false accounting failure.

## 5. State-transition verification

Existing Stage 4 and Stage 6 contracts remain authoritative for:
- Event and handler idempotency.
- OMS legal order-state transitions.
- Fill deduplication and conflicting duplicate rejection.
- Journal append-only sequence and hash-chain integrity.
- Ledger booking exactly once.
- Partial fills and incomplete execution.

Stage 8.3 adds tampering, duplicate, missing-event/fill, out-of-order, mismatched-ID and interrupted-state reconciliation cases without rewriting those state machines.

## 6. Carried limitations

The missing Stage 4 historical backtest/performance subsystem and unavailable intraday/multi-timeframe contracts remain open from Stages 8.1 and 8.2. Consequently, NAV-to-performance-reporting reconciliation cannot be claimed; no synthetic performance series is introduced.
