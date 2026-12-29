# Stage 6 — Financial and OMS Invariants

**Status:** Implementation in progress  
**Authority:** Stage 6 specification, Parts VIII–IX

Each invariant is owned by one subsystem, fails closed, and has an automated test. The Stage 6.1 ledger remains authoritative for financial state; the Stage 6.4 OMS is authoritative only for order lifecycle and fill provenance.

| ID | Formal invariant | Owner | Failure behavior | Verification |
|---|---|---|---|---|
| INV-F001 | AvailableCash ≥ 0 | Ledger | Reject transaction; no mutation | cash non-negativity tests |
| INV-F002 | ReservedCash ≥ 0 | Ledger | Reject reservation mutation | cash reservation tests |
| INV-F003 | Quantityᵢ ≥ 0 | Ledger | Reject sale/fill | inventory tests |
| INV-F004 | CostBasisᵢ ≥ 0; for Q>0, average cost = basis/Q; for Q=0, basis=0 | Ledger | Reject inconsistent state | cost-basis tests |
| INV-F005 | Every cash/inventory mutation has one identified ledger transaction | Ledger | Integrity failure | journal conservation tests |
| INV-F006 | NAV = cash + Σ(Qᵢ × markᵢ) under strict valid marks | Valuation | NAV unavailable on missing mark | strict valuation tests |
| INV-F007 | NAV − initial capital = realized PnL + unrealized PnL with no external cash flows | Accounting | Reconciliation failure | PnL identity tests |
| INV-F008 | Each fill commission is applied exactly once | Fill processor / Ledger | Duplicate fee blocked | fee idempotency tests |
| INV-F009 | One fill ID causes at most one inventory mutation | OMS / Ledger | Same-content duplicate no-op; conflicting duplicate fails | duplicate fill tests |
| INV-F010 | Order quantity is sized only from information available at decision time | Planner | Reject future-priced sizing | no-lookahead tests |
| INV-F011 | Baseline execution uses the exact eligible next-open boundary | Fill model | Reject or expire; no substitute price | next-open tests |
| INV-F012 | Historical constraints are valid at the order's effective timestamp | OMS | Reject unsupported order | metadata revision tests |
| INV-F013 | A sale cannot exceed available inventory | Ledger | Reject fill; no partial mutation | insufficient inventory tests |
| INV-F014 | No borrowing, leverage or negative cash in baseline | Ledger / OMS | Reject unaffordable buy | cash-constrained tests |
| INV-F015 | Target weights are not actual positions | Planner / Ledger | Reject target-to-holdings conflation | target separation tests |
| INV-F016 | OMS cumulative filled quantity equals unique accepted fill quantity | OMS | Reconciliation failure | order quantity tests |
| INV-F017 | Accepted quantity = cumulative filled quantity + leaves quantity, under amendment semantics | OMS | Reject transition | leaves conservation tests |
| INV-F018 | Every fill references a valid open observation or explicit deterministic fixture | Fill model | Reject/expire | missing reference tests |
| INV-F019 | Price adjustments are applied once; fee is not re-added to fill-price friction | Cost / Ledger | Reject report/accounting mismatch | no-double-count tests |
| INV-F020 | Committed ledger transactions are immutable | Ledger | Correction transaction only | journal immutability tests |
| INV-F021 | Identical ordered events, proposals, config and state yield identical results | Scheduler / OMS | Determinism gate failure | replay equality tests |
| INV-F022 | Every buy is affordable after execution-price adjustment and commission | OMS / Ledger | Scale down deterministically or reject | cash scaling tests |
| INV-F023 | Missing mandatory marks are never zero-valued assets | Valuation | Strict NAV unavailable | missing mark tests |
| INV-F024 | Terminal order states cannot regress | OMS | Record late event; no state regression | terminal-state tests |
| INV-F025 | A fill received before cancel acknowledgment is applied once | OMS / Ledger | Apply fill; retain cancel race history | cancel race tests |
| INV-F026 | Historical fills remain isolated to their dataset and metadata revisions | OMS / Fill model | Reject revision mismatch | revision isolation tests |
| INV-F027 | Replacement sequence is strictly monotonic; stale acknowledgments cannot restore leaves | OMS | Ignore stale ack with audit record | replace race tests |
| INV-F028 | A repeated fill ID with conflicting content is an integrity violation | OMS / Ledger | Hard failure; no mutation | conflicting duplicate tests |
| INV-F029 | Order state transitions are append-only and sequence-preserving | OMS | Reject overwrite | transition history tests |
| INV-F030 | Every simulated market order's liquidity flag reflects the declared model assumption | Fill model | Reject inconsistent record | liquidity provenance tests |
| INV-F031 | Same-boundary opposite-side intents for one account/instrument are prevented from self-crossing | Coordinator | Deterministic reject/offset policy | self-trade tests |
| INV-F032 | OMS fill IDs and ledger-applied fill IDs reconcile exactly | Reconciliation | Run marked unreconciled | OMS/ledger reconciliation tests |
| INV-F033 | Scheduler retries cannot double-apply a ledger fill | Scheduler / OMS / Ledger | Idempotent no-op or integrity failure | commit retry tests |
| INV-F034 | Fill cost report, Fill fee and ledger fee agree exactly | Cost / OMS / Ledger | Reject fill commit | fee/cost reconciliation tests |
| INV-F035 | Order creation and execution timestamps are monotonic and causally ordered | Scheduler / OMS | Reject future/late event | timestamp causality tests |

INV-F001–INV-F025 preserve the Stage 6 specification. Additional invariants make lifecycle, retry, provenance and reconciliation behavior explicit.
