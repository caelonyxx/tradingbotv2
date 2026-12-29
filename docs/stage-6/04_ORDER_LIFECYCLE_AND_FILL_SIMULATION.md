# Stage 6.4 — Order Lifecycle and Fill Simulation

**Status:** Complete — required implementation, coverage, lint, formatting and type-check gates passed.  
**Authority:** Principal Quantitative Systems Architect  
**Scope:** Deterministic simulated OMS, fill records, order lifecycle and ledger reconciliation

## 1. Ownership and boundaries

The OMS owns order identity, lifecycle state, accepted quantity, cumulative fills, leaves quantity and transition history. The Stage 6.1 `PortfolioLedger` remains the sole authority for cash, inventory, fees and realized PnL. The OMS never maintains a competing financial ledger.

This subsystem is simulation-only. It does not communicate with an exchange, estimate queue position, infer opening depth, or claim that a daily candle's open could absorb the entire accepted order.

Stage 2 domain records remain unchanged. Stage 6.4 composes `OrderIntent` and `Fill` with richer OMS records.

## 2. Stable lifecycle states

The OMS serializes these states:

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

Terminal states are `FILLED`, `CANCELED`, `REJECTED` and `EXPIRED`. Recovery states are not treated as accepted or completed without an explicit reconciliation action.

The transition table is implemented as a pure lookup in `oms/state_machine.py`. Invalid transitions fail closed. A duplicate terminal acknowledgment is retained as an audit transition and cannot regress the order.

## 3. Identity and quantity invariants

Each record retains the immutable Stage 2 intent, internal order ID, client order ID, original client order ID after replacement, strategy/run/proposal identity, idempotency key, decision timestamp, exact eligible timestamp, metadata revision, dataset revision and execution-model identity.

For every accepted order:

```text
accepted_quantity = cumulative_filled_quantity + leaves_quantity
cumulative_filled_quantity >= 0
leaves_quantity >= 0
```

Every fill quantity is positive. Fill IDs are deterministic and unique. Cumulative filled quantity is derived from unique accepted fills. A fill cannot exceed current leaves. Duplicate fill delivery cannot book cash or inventory twice; conflicting reuse of a fill ID fails closed.

## 4. Fill models

The default `NEXT_OPEN_ASSUMED_FULL_FILL` model uses only the exact eligible next-open reference supplied with its pinned dataset revision. It applies the configured Stage 6.3 cost engine, calculates commission on the executed quantity, and labels the assumed market-taking liquidity as `TAKER`.

The full-fill behavior is an explicit simplifying assumption, not an execution-capacity claim. The model interface records identity/version, supported order types, required fields, availability requirements, determinism, quantity policy, price policy and failure policy.

`DeterministicPartialFillModel` is a fixture-only model. Its capacity is supplied explicitly as Decimal quantities. It does not infer liquidity from daily volume, high/low/close, or queue-position probability.

## 5. Scheduler and accounting path

Every fill is represented by a typed `SIMULATED_FILL_RECORDED` Stage 4 event. The event carries fill identity, order/instrument/side, quantity, execution and reference prices, commission/currency, exact execution timestamp, market-data event ID, originating order idempotency key, model identity/version, dataset revision and simulated liquidity flag. Typed acknowledgment, cancel, replace, rejection, expiry and recovery events also traverse the Stage 4 scheduler and retain their event identities for deterministic replay.

The OMS registers a Stage 4 event handler that returns a transition proposal. The ledger booking and OMS update occur in the scheduler's commit callback. If the callback fails, Stage 4 aborts the event idempotency reservation and requeues the event. If a process stops after ledger booking but before the OMS state update, replay verifies the ledger's fill digest and completes the OMS update without applying the financial transaction again.

The fill path checks exact eligible timestamp, pinned dataset revision, model identity/version, quantity step, minimum quantity/notional, account currency, available cash and inventory. An unaffordable or otherwise invalid fill is rejected/canceled without a partial ledger mutation.

## 6. Cancel and replace races

A cancel request moves the order to `CANCEL_PENDING`; it does not immediately cancel leaves. A fill can still arrive before acknowledgment. A partial fill preserves the pending-cancel marker; a full fill wins the race. A later cancel acknowledgment is recorded but cannot regress `FILLED`.

Replacement requests use a new client order ID and monotonically increasing replacement sequence. The initial policy permits quantity reductions only. Existing fills are preserved. A fill can arrive while replacement is pending; the eventual replacement leaves are capped to current leaves. Stale acknowledgments and late acknowledgments after a full fill cannot restore old leaves. A rejected replacement restores the prior active state.

## 7. Expiration, rejection and self-trade prevention

Expiration is evaluated at or after the exact eligible execution boundary. Missing or invalid open data never triggers a substitute price or fabricated fill. The order is expired and the remaining target deviation remains observable.

Structured rejection codes include the Stage 6.4 minimum set, including invalid instrument, unknown historical constraints, quantity-step/minimum failures, insufficient cash/inventory, invalid reference price, missing open, future-data violation, unsupported order type and reconciliation failure. Original intent and reason remain attached to the order.

The baseline account-level self-trade guard rejects opposite-side intents for the same instrument at the same execution boundary. It does not claim venue-level matching or exchange self-trade prevention.

## 8. Deterministic batch ordering

Execution batches schedule eligible sells first, then a post-sell cash barrier, then buys. Within each side, instruments and order IDs are canonicalized. Stage 4 source priority preserves the sell-before-buy ordering at a shared timestamp. After sell fills commit to the ledger, Stage 6.4 reads actual available cash and scales the original buy targets proportionally, rounds down to each instrument's quantity step, enforces minimums, and checks the deterministic fill costs before scheduling buy fills. Stale planning-time cash cannot under-size or over-commit the buy batch.

## 9. Audit and reconciliation

Every transition records order ID, previous state, event type, next state, event ID, timestamp, filled quantity before/after, leaves before/after and reason. Immutable fill records retain the financial `Fill`, reference price, market-data event ID, model identity/version, dataset revision and Stage 6.3 cost report.

`reconcile_oms` verifies order cumulative quantity against unique fill records, fill digests against the ledger's applied-fill index, and account inventory against signed OMS fills. The ledger remains authoritative.

`OmsCheckpoint` captures immutable OMS orders, fills, transition history, event digests, Stage 4 idempotency entries, pending batch plans, the original position baseline and the set of ledger fills already present at that baseline. It must be checkpointed alongside the Stage 4 scheduler snapshot and Stage 6.1 ledger checkpoint; these are separate state owners and must be restored as one coordinated simulation checkpoint.

## 10. Explicit limitations

- No real exchange or broker communication.
- No queue-position or opening-depth inference.
- No historical maker/taker classification from daily OHLCV; the baseline `TAKER` flag describes the simulation assumption only.
- No venue-level matching engine or atomic exchange cancel/replace claim.
- The partial-fill model is deterministic fixture capacity, not a statistical fill-probability model.
- Historical instrument status and constraints must be resolved upstream from Stage 3/6.2 pinned metadata; unknown metadata is not invented here.


## 11. Validation record

The Stage 6.4 implementation is complete and has passed the repository's required validation gates on Python 3.11, 3.12 and 3.13.

- OMS package coverage: 97.77% in the Python 3.11 CI report, exceeding the 95% requirement.
- Stage 4 event payload coverage: 99.58%.
- Stage 4 replay coverage: 99.78%.
- Ruff lint and formatting checks: passed.
- Static type checking: passed.
- Lifecycle, recovery, deterministic fill, batch-affordability and checkpoint tests: passed.

The coverage thresholds remain unchanged; validation was achieved by extending tests rather than weakening the gates.
