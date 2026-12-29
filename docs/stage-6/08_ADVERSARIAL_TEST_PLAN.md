# Stage 6 — Adversarial and Deterministic Test Plan

**Status:** Implementation in progress  
**Authority:** Stage 6 specification, Part XI

## 1. Identity and idempotency

- Replay the same order-created, acknowledgment, fill, cancel and replace events.
- Deliver identical fill ID/content twice; assert one ledger mutation.
- Deliver the same fill ID with altered quantity, price, fee or instrument; assert integrity failure and no second mutation.
- Deliver duplicate event ID with identical content and with conflicting content.
- Retry scheduler commit after ledger application but before event-bus commit; assert no duplicate fill/fee.

## 2. Order quantity and state machine

- Enumerate every valid transition and invalid transition.
- Attempt negative/zero fill, fill overflow, leaves underflow and accepted quantity mismatch.
- Apply duplicate terminal events and ensure no state regression.
- Replace an order with a quantity below cumulative fills.
- Deliver stale, duplicate and out-of-order replacement acknowledgments.
- Fill an order before replacement acknowledgment; ensure prior fills are preserved.
- Expire an order with no valid next-open event.

## 3. Cancellation races

- Cancel request followed by partial fill then cancel acknowledgment.
- Cancel request followed by full fill then late cancel acknowledgment.
- Duplicate cancel request and duplicate acknowledgment.
- Cancel acknowledgment before request.
- Fill after cancellation acknowledgment.
- Assert every fill is booked once and terminal state never regresses.

## 4. Market data and timing

- Use same-close, prior-close, next-close, wrong timestamp and wrong dataset revision as execution references; all must fail.
- Omit the eligible open, provide invalid/nonpositive open, stale observation or mismatched instrument.
- Attempt to use same-day high/low/close/volume to change the opening fill; assert no dependency.
- Use historical metadata that is unknown, inactive, delisted or has changed lot/tick constraints.

## 5. Financial integrity

- Insufficient cash and inventory.
- Fee greater than cash available.
- Negative/non-finite commission or fill price.
- Cost report mismatch, double fee and double slippage.
- Partial fill then liquidation under weighted-average cost.
- Verify cash, inventory, fee, realized PnL, unrealized PnL and NAV identities after each committed fill.

## 6. Determinism and recovery

- Replay identical event streams in fresh engines and compare canonical order histories, fill records, cost reports, ledger journal and snapshots.
- Restore checkpoints at NEW_PENDING, ACKED, PARTIALLY_FILLED, CANCEL_PENDING and REPLACE_PENDING.
- Restore with corrupted state digest, missing fill ID, wrong dataset revision and stale sequence; fail closed.
- Change insertion order of instruments and dictionary order; canonical order outcome must remain unchanged.
- Inject a commit failure before ledger mutation and after ledger mutation; assert deterministic retry and no duplicate accounting.

## 7. Self-trade prevention

- Two strategy proposals create opposite-side intents for the same account/instrument at the same boundary.
- Same-side intents remain deterministically ordered.
- Verify no account-level opposing self-cross is generated and all prevented intents retain structured reasons.

All adversarial cases are deterministic fixtures. No test claims actual historical maker/taker classification, queue position or opening liquidity.
