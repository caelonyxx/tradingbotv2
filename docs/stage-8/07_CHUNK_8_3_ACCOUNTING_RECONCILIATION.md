# Stage 8.3 — Accounting and Cross-Stage Reconciliation

**Chunk:** 8.3  
**Branch:** `stage-8/chunk-8.3-accounting-reconciliation`  
**Authority:** Stage 8 verification sequence in `00_REPOSITORY_RECONNAISSANCE.md` §3 and verification independence rules in `01_VERIFICATION_ARCHITECTURE.md`  
**Scope:** Read-only verification of existing Stage 3–7 interfaces; no production accounting changes.

## 1. Objective

Independently establish that simulated fills reconcile to the authoritative Stage 6 ledger and that the resulting cash, inventory, cost basis, fees, realized/unrealized PnL and NAV conserve value. Verify the available OMS/order/target hand-offs without treating a production reconciliation function as its own independent oracle.

## 2. Required independent equations

For each BUY fill:

- Gross consideration = quantity × fill price.
- Cash change = −(gross consideration + buy fee).
- Inventory change = +quantity.
- Cost-basis change = gross consideration + buy fee.
- Realized PnL change = 0.

For each SELL fill:

- Allocated basis = prior basis × sold quantity / prior quantity; a full close allocates the exact remaining basis.
- Cash change = gross proceeds − sell fee.
- Inventory change = −quantity.
- Cost-basis change = −allocated basis.
- Realized PnL change = gross proceeds − sell fee − allocated basis.

For a marked portfolio:

- Inventory value = Σ(quantity × mark).
- Unrealized PnL = Σ(marked value − remaining cost basis).
- NAV = total cash + inventory value.
- With no external cash flows, NAV − initial capital = cumulative realized PnL + unrealized PnL.

All financial calculations use Decimal with the accepted 34-digit working precision. No rounding or tolerance is introduced into exact ledger comparisons.

## 3. Verification boundaries

- Independent reference replay accepts primitive fill facts and imports no production ledger, cost-basis, NAV or OMS calculation.
- Production ledger is exercised only as the system under test.
- Marked valuation is compared with an independently derived reference valuation.
- OMS fill totals, order cumulative quantities, and signed inventory are cross-checked against fill/ledger records where the public interfaces expose those facts.
- Target-to-order reconciliation checks requested side/quantity against the difference between target and current inventory, while preserving the Stage 6 planner's accepted sell-before-buy and next-open contracts.
- Reconciliation is read-only. It does not repair state, replay a fill into production, or alter orders.

## 4. Adversarial cases

At minimum cover multiple buys at different prices, partial sale, full close, fee treatment on both sides, insufficient cash, oversell, duplicate/conflicting fill identity, missing/duplicate valuation marks, order/fill quantity mismatch, untracked fills and inventory mismatch. Invalid or unavailable evidence is INDETERMINATE/FAIL as appropriate, never silently coerced to a balanced result.

## 5. Acceptance evidence

1. Independent reference equations match production ledger cash, fees, inventory, cost basis and realized PnL exactly.
2. Independent mark-to-market matches production NAV and unrealized PnL exactly.
3. PnL conservation holds for controlled no-external-flow scenarios.
4. OMS/order/fill reconciliation remains consistent across partial and completed fills, and detects deliberately corrupted records.
5. No production accounting or execution behavior is modified.
6. Full Python 3.11/3.12/3.13 regression, established coverage gates, Ruff, formatting and strict mypy pass.
7. Report exact tested commit and list any unsupported surfaces or residual limitations.

## 6. Explicit exclusions

This chunk does not implement the missing historical backtest runner, equity-curve analytics, trade aggregation or performance metrics documented in `03_STAGE_4_BACKTESTING_CALCULATION_GAP.md`. It does not claim multi-timeframe verification, live execution realism, or full Stage 8 certification.
