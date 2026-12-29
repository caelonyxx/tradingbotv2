# Stage 6 — Readiness Audit

**Status:** READY TO IMPLEMENT WITH EXPLICIT CONTRACT ADAPTATIONS  
**Scope:** Stage 6.1–6.4, portfolio accounting and deterministic historical execution simulation  
**Repository baseline:** `main` after Stage 5 final-release documentation merge  
**Safety boundary:** Offline historical simulation only; no private exchange endpoints, credentials, live orders, or real-money operations.

## 1. Upstream release status

| Stage | Status | Stage 6 dependency |
|---|---|---|
| 1 | Accepted baseline, with source documents not mirrored into this repository | Financial invariants, causal execution boundary, Decimal and audit semantics |
| 2 | Accepted | Canonical primitives, identifiers, domain types, serialization and configuration |
| 3 | PASS_WITH_DOCUMENTED_LIMITATIONS | DailyBar, immutable dataset/PIT interfaces, time-versioned instrument metadata |
| 4 | PASS_WITH_DOCUMENTED_LIMITATIONS | Event envelopes, serial scheduler, journal, replay and checkpoints |
| 5 | COMPLETE WITH DOCUMENTED LIMITATIONS | StrategyDecision and immutable TargetPortfolioProposal |

The repository contains the Stage 2–5 implementation and completion documentation. The original Stage 1 source documents are referenced by the project plan as residing in the project Library, but were not found in the current repository or in the retrieved file search. This audit therefore verifies the available accepted repository contracts and does not claim a fresh line-by-line re-audit of those absent source documents. The Stage 6 specification supplied by the owner is the controlling Stage 6 scope.

## 2. Existing contracts confirmed

### 2.1 Financial primitives and identifiers

Reuse:
- `Currency`, `Money`, `Price`, `Quantity`, `BasisPoints`, `PortfolioWeight`, and `TimestampNs` from `domain/primitives.py`.
- `InstrumentId`, `VenueId`, `StrategyId`, `RunId`, `EventId`, `OrderId`, and `FillId` from `domain/identifiers.py`.
- Canonical JSON serialization and SHA-256 identity helpers already used by domain, strategy and replay layers.

Financial state must remain Decimal-based. Existing `Price` is strictly positive and `Quantity` is nonnegative; signed position deltas therefore belong in transaction/ledger records rather than by weakening the shared primitive.

### 2.2 Existing portfolio and order domain models

Stage 2 already defines:
- `CashBalance`, `Position`, and `PortfolioSnapshot` in `domain/portfolio.py`.
- `OrderIntent`, `ExecutionReport`, and `Fill` in `domain/orders.py`.
- Stable `OrderSide`, `OrderType`, `OrderStatus`, and `LiquidityFlag` enums.

These types are intentionally thin domain records, not accounting algorithms. Stage 6 must extend or adapt these canonical records compatibly where additional fields are required. It must not create a second competing public portfolio/order/fill model. Existing serialized enum values and constructor compatibility must be preserved; new enum values, if required, are appended rather than renaming existing values. Accounting-specific journal transactions and OMS lifecycle records may be separate records because they represent distinct concepts from a position snapshot or execution report.

Known contract gaps to resolve explicitly during implementation:
- Existing `Position` does not retain cost basis, mark price, venue/currency identity, or valuation timestamp/status.
- Existing `PortfolioSnapshot` does not carry ledger sequence, fees, provenance revisions, or a valuation status.
- Existing `OrderIntent` does not carry proposal ID, eligible execution timestamp, metadata revision, or execution model identity.
- Existing `ExecutionReport` has a simpler status vocabulary than the Stage 6 lifecycle FSM.
- Existing `Fill` does not carry market-data event identity, dataset revision, model version, or explicit simulated-liquidity provenance.

The compatibility plan is to preserve the existing records and serialized fields, add only backward-compatible optional fields or explicit adapters, and use Stage 6-owned immutable records for genuinely new concepts (ledger transactions, order transitions, execution batches, cost attribution and account snapshots). Any required breaking schema change must be versioned and tested, not silently substituted.

### 2.3 Stage 3 market data and instrument metadata

Confirmed:
- `DailyBar` carries positive OHLC prices, canonical instrument/venue identity, bar boundaries, logical availability, source/revision provenance and optional volume fields.
- `InstrumentMetadataRecord` carries valid-time, knowledge-time and ingestion-availability fields, revision identity, status and normalized constraints.
- The registry provides strict as-of metadata lookup; current exchange information is not backdated.
- Missing historical listing/status/precision evidence remains unknown. Strict execution must reject unsupported orders rather than substitute current constraints.

The initial account is USDT-only and must reject non-USDT-quoted instruments. No cross-currency conversion is authorized.

### 2.4 Stage 4 event and replay infrastructure

Confirmed:
- `EventEnvelope` is immutable, versioned and carries stable identity, event type, source and availability/barrier timestamps.
- `EventScheduler` is the serial authoritative state-transition coordinator.
- Event idempotency detects conflicting reuse of event IDs/keys.
- `EventJournal` is append-only, fsync-backed, single-writer and hash chained.
- `ReplayEngine` supports deterministic full replay and checkpoint resume. Its application-state callback must be atomic/idempotent by event identity because the external application state store does not share a transaction with the journal.

Stage 6 account/OMS state must therefore expose canonical snapshot/restore data and make every callback idempotent. Do not claim cross-store exactly-once delivery beyond the existing contract.

### 2.5 Stage 5 proposal contract

Confirmed from `docs/stage-5/10_MULTI_INSTRUMENT_CONTRACT.md`:
- A proposal is an immutable target-weight instruction, not a portfolio snapshot and not actual holdings.
- Every configured instrument is represented, including zero-weight exclusions.
- Only valid LONG decisions enter the equal-weight denominator; valid FLAT and invalid/excluded instruments receive zero weight.
- No proposal is emitted when no valid LONG instrument exists.
- Proposal identity, decision timestamp, next-open eligibility, dataset revision, configuration/universe identity and decision/feature lineage are retained.
- Stage 5 has no authority to mutate cash, inventory, NAV, orders or fills.

Stage 6 must consume the exact proposal and must not rewrite its weights to hide cash or execution constraints.

## 3. Required implementation adaptations and decisions

1. **Canonical model extension:** preserve Stage 2 portfolio/order/fill types and serialized values. Extend compatibly or adapt through explicit conversion functions. New ledger/account state records are distinct from the existing projection records.
2. **Accounting ownership:** only the portfolio ledger applies cash/inventory mutations. OMS state is derived from unique accepted order/fill records and reconciled against the ledger.
3. **Decimal context:** use a scoped, explicit 34-digit Decimal context for authoritative calculations. Do not mutate process-global Decimal context at import time. Define currency and quantity quantization at the account/instrument boundary.
4. **Cash reservation:** reserved cash is part of total cash, not an additional asset. Reservations must be created/released by explicit ledger-backed events and cannot be double counted in NAV.
5. **Fee treatment:** buy commission enters acquisition cost basis; sell commission reduces net proceeds. Fill-price slippage is represented in the fill price and must not be debited again as a separate cash cost.
6. **Execution timing:** target quantities are sized from decision-time NAV and completed close (t); the next-open (t+1) is used only as execution reference. If the eligible open is missing, there is no fallback fill.
7. **Historical constraints:** use market-order quantity constraints from the metadata revision valid at the relevant historical boundary. Unknown mandatory constraints fail closed.
8. **Execution assumptions:** the initial model is explicitly `NEXT_OPEN_ASSUMED_FULL_FILL`; it is a deterministic OHLCV simulation assumption, not a claim of historical executable liquidity. Partial-fill behavior is validated with explicit deterministic fixtures only.
9. **Event registration:** new event payloads must be registered through Stage 4's explicit registry. Existing event enum values remain stable; append values only where no existing event type expresses the transition.
10. **Replay state:** account ledger, order state, idempotency keys and snapshot digests must be included in application-state snapshot/restore. Checkpoint replay must compare canonical financial state exactly.
11. **Stage 5 validity:** reject invalid/incomplete proposals and preserve Stage 5 instrument-level exclusions and reasons. Do not create substitute targets.
12. **End-to-end data gate:** the historical validation run must pin exact dataset and metadata revisions. If a complete suitable dataset/proposal series is unavailable, report the integration gate as blocked; do not manufacture performance results.

## 4. Initial profile accepted from the Stage 6 specification

- Account currency: USDT.
- Initial capital: 10,000 USDT.
- Spot, long-only, no leverage, borrowing, funding or external cash flows.
- USDT-quoted instruments only.
- Weighted-average cost.
- Daily decision at completed close; execution at next daily open.
- Commission: configurable 10 bps per executed side.
- Adverse slippage: configurable 5 bps per executed side.
- Explicit spread: unavailable/unmodeled unless genuine quote observations are supplied.
- Market impact: unmodeled baseline; never represented as measured zero.
- Strict valuation is the default; a missing mark invalidates strict NAV.

These are simulation assumptions, not current exchange fee claims.

## 5. Stage 6 implementation gates

The supplied owner specification is sufficiently detailed to begin the four chunks in order:
- 6.1 Portfolio ledger and financial accounting.
- 6.2 Rebalancing and next-open execution timing.
- 6.3 Decomposed transaction-cost framework.
- 6.4 Order lifecycle and deterministic fill simulation.

Each chunk must have its own tests, traceability and commit/PR validation. End-to-end historical execution, exact replay equivalence, financial reconciliation and the specified quality gates remain mandatory before Stage 6 can be accepted.

## 6. Readiness decision

**READY_WITH_DOCUMENTED_CONTRACT_ADAPTATIONS.**

No Stage 1–5 implementation is to be weakened. The Stage 6 implementation may proceed using the owner-supplied specification and the compatibility rules above. Any newly discovered upstream contradiction must be recorded and resolved before the affected behavior is implemented.


## 7. Implementation status update — 2026-12-29

- Chunk 6.1 (portfolio ledger and accounting) was accepted and merged in PR #23.
- Chunk 6.2 (rebalancing and execution timing) was accepted and merged in PR #24.
- Post-merge main CI run `52454196519` passed on Python 3.11, 3.12 and 3.13, including the full test suite, all dedicated coverage gates, Ruff lint/format and strict mypy.
- Chunk 6.3 (transaction-cost framework) was accepted and merged in PR #26. Post-merge main CI run `52458057229` passed on Python 3.11, 3.12 and 3.13. Chunk 6.4 (order lifecycle and fill simulation) is in implementation and validation; its acceptance remains gated on the complete Python 3.11/3.12/3.13 matrix, dedicated 95% OMS coverage, Ruff, formatting and strict mypy.


## 8. Chunk 6.4 readiness audit — order lifecycle and fill simulation

**Readiness status:** READY WITH DOCUMENTED ADDITIVE EVENT CONTRACT EXTENSIONS; IMPLEMENTATION IN PROGRESS  
**Audit date:** 2026-12-29

### 8.1 Accepted upstream contracts inspected

- Stage 2 `domain.orders.OrderIntent`: immutable market/limit order intent with strategy, run, account, proposal, decision timestamp, next-execution eligibility, quantity constraints, dataset revision and deterministic idempotency identity.
- Stage 2 `domain.orders.Fill`: canonical immutable fill with FillId, OrderId, InstrumentId, side, positive quantity, price, Decimal fee, fee currency, execution timestamp and liquidity flag. Stage 6.4 reuses this type.
- Stage 2 `domain.orders.ExecutionReport` and `OrderStatus`: retained as the coarse compatibility projection; Stage 6.4 will not replace or silently redefine these accepted values.
- Stage 3 `InstrumentIdentity` and time-valid `InstrumentMetadataRecord`: the fill processor receives the already resolved identity and metadata revision; it does not infer today's constraints for historical orders.
- Stage 3 / Stage 6.2 `ExecutionPrice`: carries the exact open price, timestamp, dataset revision and source market-data event identity.
- Stage 4 `EventEnvelope`, `EventRegistry`, `EventBus`, `EventScheduler`, `EventQueue`, `IdempotencyLedger` and scheduler snapshots: all order/fill transitions will use this event system; no second dispatcher or scheduler will be introduced.
- Stage 5 `TargetPortfolioProposal` and Stage 6.2 `RebalancePlan`, `OrderIntent`, `ExecutionBatch`: Stage 6.4 consumes accepted intents and deterministic batches without changing the target proposal.
- Stage 6.1 `PortfolioLedger.apply_fill(Fill, InstrumentIdentity, ...)`: the single authoritative cash/inventory mutation API. It already deduplicates fill IDs and fails on conflicting duplicate content.
- Stage 6.3 `ExecutionCostEngine` and `ExecutionCostReport`: per-fill price and commission terms will be calculated before a Fill is created; the resulting fee is recorded once through the Stage 6.1 ledger.

### 8.2 Compatibility decisions

1. Introduce the dedicated stable-string `OrderState` enum for the detailed OMS FSM. Keep Stage 2 `OrderStatus` stable; the OMS retains its richer state without redefining the Stage 2 compatibility projection.
2. Append additive Stage 6 lifecycle event values and `OMS_EVENT` to `EventType`; do not change or reorder existing serialized values.
3. Register the frozen typed `OmsEventPayload` in the existing Stage 4 EventRegistry under `OMS_EVENT`. It carries action, timestamp, canonical OrderIntent/OrderId references, simulated fill and instrument identity, replacement details, reason and optional structured rejection code. It does not introduce a second dispatcher.
4. Wrap the existing Stage 2 `Fill` in immutable `SimulatedFill` for execution-model identity/version, dataset revision, market-data event identity, idempotency and cost-report provenance. Do not create a competing Fill domain type.
5. Use the Stage 4 scheduler's prepared-dispatch / coordinator-commit flow. The OMS transition is prevalidated before ledger application; retry handling checks event, OMS fill and ledger fill digests so a committed ledger fill cannot be applied twice, including recovery after an interrupted coordinator commit.
6. Preserve Stage 6.2 sell-first execution batches and proportional buy scaling. The OMS also exposes deterministic sell-first batch submission with an account-level same-boundary self-cross guard.

### 8.3 Known execution-model limitation

The baseline `NEXT_OPEN_ASSUMED_FULL_FILL` is a deterministic OHLCV research assumption. It is not evidence of historical exchange liquidity, opening depth, queue position or executable volume. The initial fill is labeled simulated TAKER consistently with the market-order assumption. Partial fills are supported by explicit deterministic capacity fixtures, not inferred from daily volume.

### 8.4 Readiness conclusion

No missing upstream financial ledger or order-intent contract blocks Chunk 6.4. The only required additions are the backward-compatible detailed lifecycle/event contracts described above. Real exchange connectivity, authentication, private endpoints and live trading remain excluded.


## 9. Chunk 6.4 implementation evidence — in progress

The implementation branch `stage-6/6.4-order-lifecycle-fill-simulation` now contains:

- A Stage 4-scheduled `OrderManager` with deterministic `OrderState` transitions, replacement chains, cancel/fill races, terminal-state non-regression and structured `OrderRejection` records.
- The `NEXT_OPEN_ASSUMED_FULL_FILL` model and an explicit capacity-limited partial-fill fixture model. Fill creation requires exact eligible-open timestamp, pinned dataset revision and instrument identity; no OHLCV fallback is used.
- Per-fill Stage 6.3 cost attribution and Stage 6.1 ledger booking. Cash, inventory, quantity, fee, realized-PnL and fill-content digests are reconciled.
- A combined checkpoint containing ledger, scheduler, OMS history/fills/rejections, execution-model IDs, dataset revisions and configuration hashes. Recovery handles a ledger commit that occurred before the OMS in-memory commit without double booking.
- An additive 95% OMS coverage gate in `.github/workflows/ci.yml`, plus adversarial tests for partial fills, cancel/replace races, duplicate/conflicting fills, missing opens, insufficient cash/inventory, replay, checkpoint restore and financial reconciliation.

This is an implementation evidence record, not a completion declaration. Final acceptance is withheld until the latest branch head passes every required CI job on Python 3.11, 3.12 and 3.13, including dedicated coverage, Ruff lint, format and strict mypy.
