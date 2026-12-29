# Stage 6.1 — Portfolio Ledger and Accounting

**Status:** ACCEPTED AND MERGED — PR #23; Python 3.11/3.12/3.13 CI passed, including the 98% ledger coverage gate, Ruff lint/format and strict mypy.

## Ownership

`PortfolioLedger` is the only component that mutates simulated cash and inventory. Strategy proposals and order planning are inputs only. A fill is booked as one atomic ledger operation after validating account currency, instrument identity, fee currency, available cash or inventory, and fill identity.

The account starts with a zero-cash pre-state and a ledger-backed initial-capital transaction that establishes 10,000 USDT. No artificial PnL is introduced.

## Accounting policy

- Decimal is authoritative for cash, quantity, fill price, fees, cost basis and PnL.
- Weighted-average cost is the only supported policy.
- Buy fee is capitalized into acquisition cost basis.
- Sell fee reduces net sale proceeds.
- A fee is applied once, as part of the fill booking.
- Full liquidation sets quantity and cost basis to zero and average entry cost to unavailable.
- Negative inventory and insufficient available cash are rejected before any state mutation.
- Reserved cash moves between available and reserved buckets; total cash and NAV do not change.
- The account is single-currency USDT and rejects non-USDT quote or fee currencies.

## Journal and identity

Each committed transaction has a deterministic content identity, idempotency key, contiguous ledger sequence, previous/resulting state digests, and a SHA-256 record-chain link. Explicit corrections append a new record referencing the original transaction, reason, correcting event and operator/system source; original transactions are never overwritten. Duplicate fill IDs are rejected; reusing a fill ID with different content is an integrity failure. The ledger state is immutable and checkpointable. Checkpoint restoration validates account/configuration identity, journal sequence, account ownership and the final state digest.

`LedgerJournal` supports an append-only JSONL file with a single-writer lock, fsync after each transaction, deterministic hash-chain validation, exact reopen/reload, and fail-closed rejection of an incomplete trailing record. The journal and Stage 4 event journal do not share a transaction; account callbacks remain idempotent and checkpoint state is validated against the ledger journal. No cross-store exactly-once guarantee is claimed.

## Valuation and snapshots

Strict valuation requires a mark for every nonzero position at the requested valuation timestamp. A future mark is rejected. Last-known indicative valuation is separately labeled `STALE_INDICATIVE`, retains the mark timestamp, and is not projected as a strict Stage 2 `PortfolioSnapshot`.

NAV is calculated from total cash (available plus reserved) and actual inventory only. Targets and unexecuted orders are excluded. Exposure is unavailable for nonpositive NAV. Snapshots carry ledger sequence, configuration identity, dataset revision references, fees, PnL and valuation status. `to_domain_snapshot` adapts a strict account snapshot to the accepted Stage 2 portfolio projection rather than introducing a competing public snapshot contract.

## Reconciliation

The implementation checks:
- Nonnegative available/reserved cash and inventory.
- Zero cost basis for zero inventory.
- NAV = total cash + marked inventory value.
- With no external cash flows, NAV − initial capital = realized PnL + unrealized PnL.

All accounting reconciliation is exact Decimal equality; no unexplained residual is accepted.

## Validation coverage added

Unit and property tests cover initial capital/NAV, multiple purchases and weighted-average cost, entry fees, partial sale, full liquidation, exit fees, realized/unrealized PnL, duplicate and conflicting fill IDs, insufficient cash, insufficient inventory, strict missing-mark rejection, indicative stale marks, reservation/release cash conservation, Stage 2 snapshot adaptation, exact ledger checkpoint restoration, durable journal reopen/corruption detection, append-only cash and inventory corrections, and ledger/journal conservation failures. CI enforces 98% coverage of the authoritative ledger module.

## Remaining 6.1 release work

- CI must pass across Python 3.11, 3.12 and 3.13 with Ruff, formatting and strict mypy.
- Expand property/adversarial coverage and connect the ledger to the full historical execution/replay pipeline.
- Complete end-to-end dataset/revision-pinned valuation and replay integration.
