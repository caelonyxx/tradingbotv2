# Stage 6 — OMS and Accounting Reconciliation

**Status:** Implementation in progress  
**Authority:** Stage 6 specification, Parts VII, VIII and X

## 1. Ownership

The OMS owns order state, accepted/cumulative/leaves quantities, replacement chains and simulated fill provenance. The Stage 6.1 ledger alone owns cash, inventory, cost basis, fees booked, realized/unrealized PnL and NAV. The OMS must never maintain a competing cash or inventory ledger.

## 2. Order reconciliation

For every order chain:

- cumulative filled quantity = sum of unique accepted fill quantities
- accepted quantity = cumulative filled quantity + leaves quantity
- leaves quantity ≥ 0
- cumulative filled quantity ≥ 0

For each fill:

- FillId is unique across the account.
- Fill.order_id and instrument/side match the parent order.
- Fill quantity is positive and does not exceed the order's pre-fill leaves.
- Fill price and fee are finite and positive/nonnegative respectively.
- Fill execution timestamp equals the eligible next-open boundary.
- Fill dataset revision and market-data event identity match the execution reference.
- Cost report FillId, OrderId, quantity, price, fee currency and commission agree exactly with the canonical Fill.

## 3. Ledger reconciliation

The ledger-applied fill identity set must equal the OMS accepted-fill identity set for committed fills. For each instrument, inventory equals the signed sum of unique buy and sell fills. Cash equals initial capital less buy gross notional and buy fees plus sell gross proceeds less sell fees, subject only to explicitly recorded Stage 6.1 transactions.

The ledger remains authoritative for cash and inventory. OMS values are checked against it and never used to repair it silently.

## 4. PnL and NAV reconciliation

For valid strict marks:

- NAV = available cash + reserved cash + sum(quantity × mark price)
- total PnL = NAV − initial capital
- total PnL = realized PnL + unrealized PnL

Entry commission is already included in weighted-average cost basis; exit commission is deducted from sale proceeds. Execution slippage is reflected in the actual fill price. It must not be debited a second time as a separate fee.

## 5. Reconciliation result

A reconciliation result is immutable and contains account/run identity, timestamp, ledger sequence, order count, fill count, OMS/ledger fill-ID digests, quantity residuals, cash residual, fee residual, inventory residuals, PnL residual, dataset revision references, status and structured failure reasons.

Status is PASS only when all exact Decimal identities and unique-ID sets reconcile. No tolerance may conceal an unexplained authoritative Decimal residual. Float analytics are not used for authoritative reconciliation.

## 6. Checkpoint and replay

A combined execution checkpoint includes the Stage 4 scheduler snapshot, OMS snapshot, Stage 6.1 ledger checkpoint, event/fill idempotency state, order transition sequence, execution-model/configuration hashes and dataset revision references. Restore must verify schema versions, state digests, sequence monotonicity and OMS/ledger fill-ID equality before processing another event.
