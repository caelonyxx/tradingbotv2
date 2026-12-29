# Stage 6.4 — Order Lifecycle and Fill Simulation

**Status:** Implementation in progress  
**Stage:** 06  
**Chunk:** 6.4  
**Authority:** Stage 6 Portfolio Accounting & Execution Simulation specification

## 1. Scope and ownership

Chunk 6.4 owns simulated order lifecycle state, execution reports, fill-model invocation, fill idempotency, cancellation/replacement semantics, and OMS-to-ledger reconciliation. It is a historical deterministic simulator only. No exchange connection, authentication, private endpoint, API-key management, broker routing or live order is permitted.

The Stage 2 `OrderIntent` and `Fill` remain canonical domain records. The Stage 6 OMS wraps them with lifecycle and simulation provenance rather than introducing competing domain types.

## 2. Order identity and state

Order identity is deterministic from the Stage 6.2 intent. The OMS records account, strategy/run, proposal, instrument/venue, side/type, accepted quantity, cumulative filled quantity, leaves, timestamps, execution model, dataset revision, idempotency key and replacement-chain identity.

The detailed lifecycle uses the dedicated stable-string `OrderState` enum:

- `NEW_PENDING`
- `ACKED`
- `PARTIALLY_FILLED`
- `REPLACE_PENDING`
- `CANCEL_PENDING`
- `FILLED`
- `CANCELED`
- `REJECTED`
- `EXPIRED`
- `ORPHANED`
- `UNKNOWN_RECONCILE`

Stage 2 `OrderStatus` remains unchanged for compatibility. It is not used as the detailed OMS state machine.

Terminal states are FILLED, CANCELED, REJECTED and EXPIRED. ORPHANED and UNKNOWN_RECONCILE are recovery states and never imply acceptance or completion.

## 3. State transition contract

| Current | Event | Next |
|---|---|---|
| NEW_PENDING | VALIDATED / ACKNOWLEDGED | ACKED |
| NEW_PENDING | REJECT | REJECTED |
| NEW_PENDING | EXPIRE | EXPIRED |
| ACKED | PARTIAL_FILL | PARTIALLY_FILLED |
| ACKED | FULL_FILL | FILLED |
| ACKED | CANCEL_REQUEST | CANCEL_PENDING |
| ACKED | REPLACE_REQUEST | REPLACE_PENDING |
| PARTIALLY_FILLED | PARTIAL_FILL | PARTIALLY_FILLED |
| PARTIALLY_FILLED | FULL_REMAINDER_FILL | FILLED |
| PARTIALLY_FILLED | CANCEL_REQUEST | CANCEL_PENDING |
| PARTIALLY_FILLED | REPLACE_REQUEST | REPLACE_PENDING |
| CANCEL_PENDING | FILL | PARTIALLY_FILLED or FILLED |
| CANCEL_PENDING | CANCEL_ACK | CANCELED |
| PARTIALLY_FILLED | CANCEL_ACK after pending cancel | CANCELED |
| REPLACE_PENDING | REPLACE_ACK | ACKED or PARTIALLY_FILLED |
| REPLACE_PENDING | REPLACE_REJECT | previous valid state |
| Terminal | Duplicate event | no state change |

A fill arriving while cancellation is pending is still applied once. A cancel acknowledgment after a full fill is recorded as late and cannot regress FILLED. A partial fill received during cancel pending preserves the pending-cancel flag so a later acknowledgment can cancel the remaining leaves.

## 4. Quantity invariants

For each order chain:

`accepted_quantity = cumulative_filled_quantity + leaves_quantity`

All quantities are Decimal, nonnegative, and bounded. Every fill quantity is positive. Cumulative fill quantity equals the sum of unique accepted fill records. A fill cannot exceed current leaves. Replacements preserve all prior fills and update accepted/leaves quantities only after a valid acknowledgment.

## 5. Fill model

The baseline model is `NEXT_OPEN_ASSUMED_FULL_FILL`:

1. Require an acknowledged order and exact eligible next-open timestamp.
2. Require an exact `ExecutionPrice` timestamp and dataset revision, plus a matching `InstrumentIdentity` and market-data event identity.
3. Validate time-valid instrument constraints and final notional.
4. Apply the Stage 6.3 cost engine once to the open reference.
5. Calculate commission on the adjusted fill notional.
6. Create a deterministic Stage 2 `Fill` with TAKER liquidity assumption.
7. Wrap it in an immutable `SimulatedFill` carrying market-data event ID, dataset revision, execution-model ID/version, idempotency key and cost report.
8. Publish a typed `OMS_EVENT` through the Stage 4 scheduler and apply the Fill to the Stage 6.1 ledger exactly once.

The full-fill assumption is explicitly a deterministic OHLCV research assumption, not a claim of historical exchange executability. Daily high, low, close and full-day volume cannot be used to modify an opening fill.

A deterministic capacity-limited fixture model independently tests partial fills. It does not infer opening liquidity or queue-position probability. The model contract declares supported order types, required market fields, availability requirements, quantity policy, price-reference policy and failure policy.

## 6. Transaction costs and ledger application

Each unique fill has one Stage 6.3 `ExecutionCostReport`. The fee stored in the Stage 2 `Fill` is the same fee applied by `PortfolioLedger.apply_fill`; no second fee transaction is applied. The ledger remains the only authoritative owner of cash, inventory, cost basis and PnL.

The event coordinator prevalidates the OMS transition before applying the ledger fill. Ledger application precedes the in-memory OMS record update. If the scheduler retries after an interruption, OMS event identity and the ledger's canonical fill digest are checked; an already committed matching fill is not applied again, while conflicting content is an integrity failure. The combined execution checkpoint captures the ledger, scheduler, OMS, execution-model IDs, dataset revisions and configuration hashes.

## 7. Cancellation and replacement

A cancel request enters CANCEL_PENDING; it is not cancellation confirmation. Fills may still arrive until the acknowledgment. A fill before acknowledgment is booked once. A late acknowledgment after FILLED is retained in audit history and does not regress state.

Replacement uses an order-chain identity and monotonically increasing replacement sequence. It records original client order ID, new client order ID, prior leaves, requested new leaves, cumulative fills and acknowledgment/rejection. Stale or duplicate acknowledgments cannot restore old leaves quantities. A replacement cannot erase prior fills or request total quantity below cumulative filled quantity.

## 8. Rejections, expiration and recovery

Rejections retain the original request and a stable structured code. Rejected orders cannot partially mutate the ledger. Missing/invalid next-open observations never fall back to a prior close or next close. Expiration is recorded at the eligible boundary.

ORPHANED and UNKNOWN_RECONCILE require explicit reconciliation; neither is silently converted to ACKED or FILLED.

## 9. Deterministic event integration

All order/fill transitions are scheduled through the Stage 4 `EventScheduler` and dispatched through the existing `EventBus`. The OMS does not create a second dispatcher. A typed `OmsEventPayload` is registered in the existing EventRegistry as `OMS_EVENT`; its action and timestamp are validated by the scheduler schema.

OMS actions include order creation, validation, rejection, partial/full fill, cancel request/acknowledgment, replacement request/acknowledgment/rejection, expiration and reconciliation-state markers. Per-fill commission attribution is carried in the fill report and booked by the ledger exactly once. Event IDs and fill IDs are deterministic; replay uses the same scheduler ordering and idempotency rules.

## 10. Required tests

- Every FSM transition and invalid transition.
- Order identity and deterministic replay.
- Accepted, rejected and expired orders.
- Full and capacity-limited partial fills.
- Fill quantity overflow and leaves conservation.
- Duplicate and conflicting fill IDs.
- Fee applied once per fill.
- Exact next-open and dataset-revision checks.
- Missing open and invalid instrument constraints.
- Cancel request, fill during cancel pending, late cancel acknowledgment.
- Replace sequence, stale/duplicate acknowledgment, rejected replacement and replacement after fills.
- OMS restart and combined scheduler/ledger checkpoint restoration.
- Scheduler retry after coordinator failure.
- Ledger/OMS fill, cash, inventory and fee reconciliation.
- Deterministic sell-first / canonical instrument order.
- Self-trade prevention across same-boundary opposite intents.

Acceptance requires the OMS and fill-processing coverage thresholds, full Python 3.11/3.12/3.13 CI, Ruff, strict mypy, deterministic replay and exact ledger reconciliation.
