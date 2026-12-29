# Stage 7.1 — Portfolio Constraints Acceptance Report

**Project:** Momentum Research Lab / TradingBotV2  
**Repository:** caelonyxx/tradingbotv2  
**Chunk:** 7.1 — Portfolio Constraints  
**Accepted commit:** c6f0a2881daccbd73632a9567ee396b0b0d3bc91  
**CI run:** 52475915932 — successful on Python 3.11, 3.12 and 3.13  
**Decision:** ACCEPTED

> **Acceptance-scope clarification:** The original acceptance above applies to commit `c6f0a2881daccbd73632a9567ee396b0b0d3bc91`. Subsequent foundational-integrity hardening was separately validated and accepted on commit `5204df74f89bc39fef9db8d99dce251dd09a213d` by CI run `52636836975`, which passed the complete Python 3.11/3.12/3.13 matrix, full test suite, all Stage 4–6 coverage gates, the dedicated Stage 7.1 integrity-contract coverage gate, Ruff lint/format and strict mypy. See the [current Master Plan](../../MASTER_PLAN.md) and [Stage 7 readiness audit](00_STAGE_READINESS_AUDIT.md).

## 1. Scope delivered

- Typed immutable constraint rules, configuration, allocation, eligibility, liquidity and cost records.
- Stage 5 StrategyDecision and InstrumentExclusion adapter, with future-decision rejection and retained decision/feature/exclusion lineage.
- Stage 1 / ADR D-042 eligibility precedence and explicit no-allocation outcome.
- Instrument weight bounds, long-only, gross/net/group exposure, turnover conventions, liquidity participation and observation-window provenance, aggregate and asset-specific transaction-cost limits, cash balance, cash feasibility, minimum positions and fully-invested constraints.
- Stage 6.3 ExecutionCostTerms adapter. Unavailable or unmodeled components fail closed; aggregate and per-instrument costs reconcile and retain model/scenario/configuration identity.
- Deterministic preflight infeasibility detection, canonical input/rule/scope ordering, structured evaluation states and diagnostics.
- Canonical serialization of policy configuration, complete immutable evaluation input, snapshot identity and evaluation results.
- Unit, property-based, adversarial and integration tests, plus mathematical/API documentation.

## 2. Acceptance matrix

| Requirement | Evidence | Result |
|---|---|---|
| Invalid instruments cannot receive nonzero target weight | Eligibility and adversarial unit tests | PASS |
| Valid LONG instruments remain independently eligible | Mixed valid/invalid Stage 5 integration test | PASS |
| Valid FLAT instruments receive zero weight | Stage 5 adapter and constraint tests | PASS |
| No valid LONG instruments produce explicit no-allocation | No-allocation precedence tests | PASS |
| Contradictory bounds/exposure/diversification are detected | Preflight infeasibility tests | PASS |
| Liquidity and cost inputs preserve provenance and causality | Timestamp, participation, Stage 6.3 adapter tests | PASS |
| Aggregate and asset-specific cost estimates reconcile | Independent adapter tests | PASS |
| Turnover convention is consistent and deterministic | L1/half-L1 reference and property tests | PASS |
| Missing mandatory information fails closed | Missing input adversarial tests | PASS |
| Constraint reports serialize canonically and retain lineage | Serialization tests | PASS |
| No implicit constraint relaxation or ledger mutation | Pure evaluator and boundary inspection | PASS |
| Existing Stage 1–6 regressions remain intact | Full repository CI matrix | PASS |

## 3. Automated validation

The final acceptance CI run, 52475915932, completed successfully for all supported Python versions:

- Python 3.11: full test suite, existing coverage gates, Ruff lint, Ruff formatting and strict mypy — PASS.
- Python 3.12: full test suite, existing coverage gates, Ruff lint, Ruff formatting and strict mypy — PASS.
- Python 3.13: full test suite, existing coverage gates, Ruff lint, Ruff formatting and strict mypy — PASS.

The complete pytest run reported **1,274 passed** on each Python version. Existing Stage 4, Stage 5 and Stage 6 coverage gates all passed. No existing test was deleted, skipped, weakened or rewritten, and no dependency was added.

Coverage subprocesses emitted the existing NumPy module-reload warning from computation/buffers/ring_buffer.py. It did not fail the full pytest run or any coverage gate; it remains an upstream operational warning for later system-wide verification.

## 4. Boundary verification

Stage 7.1 does not submit orders, connect to live venues, mutate cash/inventory, alter fills or write to the Stage 6 ledger. Liquidity is an explicit historical capacity estimate, not a future fill guarantee. Stage 6 remains authoritative for execution, realized costs and accounting.

## 5. Decision and next permitted work

Stage 7.1 satisfies its acceptance criteria and is accepted. Stage 7.2 — Covariance & Optimization Engine — may now begin as a separate chunk. Stage 7.3 and Stage 8 remain unimplemented. Stage 8 must not begin until all Stage 7 chunks and combined Stage 7 acceptance have passed.

## 6. Foundational integrity hardening acceptance

The follow-up hardening added explicit constraint dimensions and currency compatibility, separated liquidity observation time from logical availability time, required a lowercase SHA-256-formatted source revision identifier, and added adversarial coverage for invalid units, currencies, timestamps and revision identifiers. The identifier's format is validated; external source bytes are not independently hashed or verified by Stage 7.1.

**Accepted hardening commit:** `5204df74f89bc39fef9db8d99dce251dd09a213d`  
**CI run:** `52636836975`  
**Result:** PASS on Python 3.11, 3.12 and 3.13. All jobs passed, including the full test suite, Stage 4–6 coverage gates, dedicated Stage 7.1 integrity-contract coverage, Ruff lint/format and strict mypy.

**Final Stage 7.1 decision:** ACCEPTED, including foundational integrity hardening. Stage 7.2 may proceed as a separate chunk.