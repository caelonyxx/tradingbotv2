# Stage 6.2 — Rebalancing and Execution Timing

**Status:** ACCEPTED AND MERGED — PR #24; post-merge main CI passed  
**Stage:** 06  
**Chunk:** 6.2  
**Authority:** Stage 6 Portfolio Accounting & Execution Simulation specification

## 1. Scope

Chunk 6.2 transforms a valid Stage 5 `TargetPortfolioProposal` into deterministic immutable Stage 2 `OrderIntent` records. It does not submit, acknowledge, fill, cancel, or otherwise execute orders. The portfolio ledger remains the only owner of cash and inventory.

The planner consumes:

- A valid Stage 5 target proposal.
- A strict Stage 6 account snapshot.
- Timestamped decision-close prices pinned to the proposal dataset revision.
- Time-valid Stage 3 instrument metadata.
- Canonical Stage 3 instrument identities.
- Active portfolio account configuration.
- Execution assumptions and deterministic run identity.

## 2. Information and timing boundary

A proposal is created after completed bar (t). The planner requires the account snapshot and decision prices to refer to the proposal decision timestamp. The immutable snapshot cutoff remains a separate PIT parameter and is not constrained to be earlier than the decision timestamp; Stage 3 independently enforces knowledge time and ingestion cutoff semantics.

Order sizing uses only the completed decision close:

- Target notional = target weight × decision-time NAV.
- Target quantity = target notional ÷ decision close, rounded down to the historical quantity step.
- Quantity delta = target quantity − current quantity.

Positive delta creates BUY; negative delta creates SELL; zero delta creates no order. The order's eligible timestamp is taken from the Stage 5 proposal and must not precede the decision timestamp. They are equal when the decision is available exactly at a UTC daily open (zero publication lag); Stage 1 phase ordering processes the decision before that open. The next-open price is not available to the sizing calculation.

## 3. Instrument eligibility and precision

The planner performs a point-in-time metadata lookup at the eligible execution timestamp, constrained by the proposal decision timestamp and snapshot cutoff. It requires:

- Binance Spot instrument identity and USDT quote currency.
- Metadata with historical validity evidence.
- Knowledge available by decision time and ingestion available by the immutable cutoff.
- Metadata valid at the eligible execution boundary.
- ACTIVE status and listing/delisting validity.
- A known market quantity step, minimum quantity, maximum quantity and minimum notional; MARKET_LOT_SIZE values take precedence and LOT_SIZE values are used only when no relevant unknown source filter is recorded.

Unknown mandatory LOT_SIZE, MARKET_LOT_SIZE, MIN_NOTIONAL or NOTIONAL filters fail closed. Missing historical market minimum quantity, maximum quantity or minimum notional constraints also fail closed. Quantity calculations use Decimal and round down to the applicable step. Known minimum/maximum quantity and notional filters are checked using the decision close and checked again at the execution boundary using the simulated fill reference.

An instrument-level metadata or price failure produces a structured planning rejection and does not silently alter the Stage 5 proposal or invalidate unrelated instruments.

## 4. Deterministic order identity

Each immutable Stage 2 OrderIntent retains account, strategy version, proposal, venue, target/current quantities, decision reference price, decision and eligible timestamps, market quantity constraints, metadata revision, execution model, strategy configuration hash, dataset revision and idempotency identity.

Order IDs and idempotency keys are SHA-256 identities derived from canonical order content and experiment inputs. Wall-clock randomness is not used. Sells and buys are each sorted by canonical InstrumentId; one instrument cannot receive opposing intents from a single rebalance plan.

## 5. Execution batch and cash scaling

Execution batching is performed at the eligible next-open boundary. Sells are ordered before buys. Buy scaling receives the actual post-sale available cash from the ledger; it does not estimate or pre-spend expected sell proceeds.

For each buy, the configured adverse slippage and per-side commission assumptions are applied to the exact next-open reference to estimate required cash. If total required cash exceeds available post-sale cash, calculate a common scaling factor:

`alpha = min(1, available_cash / total_required_cost)`

Scale each buy quantity by alpha, round down to its historical quantity step, and revalidate quantity and notional filters at the adjusted buy fill reference.

Sell intents are also revalidated at the execution boundary using the adverse sell fill reference (next-open price reduced by configured slippage). Sell intents that fail historical quantity or notional constraints are retained in the batch with structured rejection reasons and are excluded from eligible sell intents. The batch preserves original and eligible sell intents, sell rejections, original and scaled buy intents, rejected buys, discarded quantity residuals, original/remaining required cash, scaling factor, price-event references, dataset revision and execution configuration hash.

The default assumptions are configurable simulation inputs: 10 bps commission per side and 5 bps adverse slippage per side. They are not claimed to be a current venue fee schedule or a measured execution result.

## 6. Failure semantics

The planner fails globally for inconsistent proposal/snapshot boundaries, wrong account currency, wrong dataset revision, future decision prices, or invalid proposal completeness. Instrument-specific metadata, status, identity, precision and missing-price failures are retained as structured rejections while unaffected instruments continue.

At the execution boundary, missing, wrong-timestamp or wrong-revision open references raise a fail-closed execution-price error. No close or substitute price is used. Cash scaling never mutates the ledger or target proposal.

## 7. Tests and acceptance

Tests cover decision-close sizing, next-open eligibility, deterministic identity, canonical order sorting, missing/invalid/inactive metadata, PIT metadata checks, market quantity-step rounding, minimum notional, current holdings absent from the proposal, no-change targets, partial reductions, sell-first ordering, buy and sell execution-boundary constraint checks, proportional cash scaling, price gaps, residual cash, zero affordability, missing opens and wrong execution timestamps/revisions.

Acceptance additionally requires a dedicated 95% execution-planning coverage gate, the full Python 3.11/3.12/3.13 matrix, Ruff lint/format and strict mypy. End-to-end order lifecycle and fill application remain in Chunk 6.4.


## 8. Acceptance evidence

- Full repository test suite: **946 passed** on Python 3.11, 3.12 and 3.13.
- Dedicated execution-planning coverage gate: **96.11%**, above the required 95% threshold, on all three Python versions.
- Ruff lint and Ruff formatting checks passed.
- Strict mypy passed.
- The Stage 6.2 implementation is deterministic and historical-only. It creates order intents and execution batches but does not submit orders, simulate fills, or mutate the authoritative portfolio ledger; those responsibilities remain in Chunk 6.4.
- Sell and buy constraints are both revalidated at the next-open execution boundary using their adverse simulated fill references. Rejected sells and buys remain explicitly traceable.
- PR validation run: `52453642155` (Python 3.11/3.12/3.13 matrix).
- Merge commit: `035a2451dff17a2b66cad85df6f5865bd6dde3b2`.
- Post-merge main CI run: `52454196519` passed on Python 3.11, 3.12 and 3.13.
