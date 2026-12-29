# Stage 7.1 — Portfolio Constraints

**Status:** ACCEPTED — original acceptance and subsequent foundational integrity hardening are recorded in 02_CHUNK_7_1_ACCEPTANCE_REPORT.md.  
**Authority:** Stage 7 Portfolio Optimization & Risk Management specification  
**Scope:** Declarative allocation constraints, eligibility, preflight infeasibility and deterministic evaluation.

## Ownership and boundaries

The Stage 7.1 evaluator is a pure portfolio-proposal validator. It consumes immutable allocation and account inputs and returns immutable diagnostic records. It does not mutate the Stage 6 ledger, positions, cash, orders, fills or historical state. Stage 6 remains authoritative for realized execution and accounting.

Financial amounts use the existing Stage 2 Decimal, Money, Currency, InstrumentId and TimestampNs types. Every numeric constraint threshold and instrument bound declares a dimension: portfolio weight, currency amount, or count. Currency-denominated rules must declare the same currency as account NAV; dimensionless and count rules must not declare a currency. Liquidity capacity carries its participation limit, observation window, market observation timestamp, logical availability timestamp, source reference and lowercase SHA-256-formatted source revision ID. Logical availability must not precede observation and must be no later than the decision timestamp. This chunk validates the revision identifier's format but does not independently hash or verify external source bytes. Estimated transition costs are adapted from the accepted Stage 6.3 ExecutionCostTerms interface; unavailable/unmodeled components fail closed. Aggregate and per-instrument amounts must reconcile and retain model ID/version, scenario ID and configuration hash. These are supplied inputs; this chunk does not infer opening depth or execution capacity from daily OHLCV.

## Eligibility precedence

The Stage 5 adapter converts immutable StrategyDecision records and InstrumentExclusion records into explicit eligibility states. It rejects decisions timestamped after the portfolio decision. Missing decisions become an explicit invalid state rather than a fabricated FLAT signal. The evaluator implements Stage 1 and ADR D-042:

- Every target instrument requires an explicit eligibility record and explicit target weight.
- Invalid instruments receive exactly zero weight.
- Valid FLAT instruments receive exactly zero weight.
- Valid LONG instruments are evaluated independently.
- One invalid instrument does not invalidate an otherwise valid instrument when its own weight is zero.
- If no valid LONG instrument remains and the proposal is all-zero, the report returns NO_ALLOCATION.

No invalid weight is silently redistributed and no missing signal is converted to FLAT.

## Declarative rule model

Each immutable ConstraintRule carries a unique identifier, category, scope, threshold or bounds, severity and enabled state. ConstraintConfiguration carries a policy version, explicit turnover convention and numeric tolerance. Duplicate IDs, invalid bounds, non-finite thresholds and malformed scopes are rejected at construction.

Supported rule categories:

| Category | Measurement / policy |
|---|---|
| Instrument weight | Absolute instrument allocation against configured minimum/maximum |
| Long-only | Reject any negative target weight |
| Gross exposure | Sum of absolute target weights |
| Net exposure | Absolute sum of target weights |
| Group exposure | Sum of absolute weights in the explicitly scoped group |
| Turnover | L1 weight change or half-L1, according to the policy |
| Transaction cost | Explicit Stage 6 aggregate estimate and optional reconciled per-instrument estimates |
| Liquidity | Per-instrument trade notional versus the lesser of rule cap and supplied capacity |
| Cash balance | Minimum available cash |
| Cash feasibility | Available cash plus estimated sales, less estimated buys and supplied transition cost; must preserve the configured reserve |
| Minimum positions | Count of nonzero valid LONG allocations |
| Fully invested | Net target exposure compared with the configured target and numeric tolerance |

Allocation weights are finite Decimal values and are not silently clipped to a unit interval; leverage is governed by explicit instrument, gross and net exposure rules. Turnover is sum(abs(target weight minus current weight)) for GROSS_L1. ONE_WAY_HALF_L1 reports half that amount. The convention is explicit and cannot change between consumers without changing policy configuration.

Liquidity is an allocation-level notional check, not a future fill prediction. The upstream capacity must be explicit. Cash feasibility is an estimate based on target/current weights, NAV, available cash and Stage 6 cost estimate; Stage 6.2/6.4 still performs authoritative execution-boundary cash scaling and fill validation.

## Evaluation states and infeasibility

Individual results distinguish SATISFIED, VIOLATED, INFEASIBLE, MISSING_REQUIRED_INFORMATION, NOT_APPLICABLE and EVALUATION_FAILURE. Fatal and hard violations block the report; warning-only violations remain visible and do not override hard failures.

Preflight checks detect contradictory instrument minimums against gross exposure and fully-invested caps, and minimum diversification beyond the valid LONG universe. The evaluator never relaxes a constraint. Unexpected exceptions are not swallowed; arithmetic or value failures during an individual rule are represented as evaluation failures.

Every rule includes its mathematical definition, unique ID/category, scope, severity, configured threshold/bounds and enabled state. Evaluation reports retain the full immutable evaluation input, input snapshot ID and policy configuration. Stage 5 decision/feature hashes and exclusion references remain attached to eligibility records.  Each result includes its constraint ID/category, severity, measurement, threshold, violation magnitude, evaluation timestamp and diagnostic. Reports are immutable and serialize through the Stage 2 canonical JSON serializer.

## Tests

- Unit tests: Stage 1 precedence, invalid allocations, missing eligibility/weights, no-allocation outcomes, exposure, instrument/group concentration, long-only, turnover conventions, liquidity, costs, cash feasibility, minimum diversification, fully-invested constraints, disabled/warning rules, deterministic permutation and canonical serialization.
- Property tests: L1 turnover identity and gross/net exposure invariants.
- Adversarial tests: contradictory minimum weights, insufficient eligible instruments, missing mandatory liquidity/cost inputs and malformed constraints.

## Acceptance gate

The revised chunk passed the full repository Python 3.11/3.12/3.13 CI matrix, existing Stage 4–6 regression/coverage gates, the dedicated Stage 7.1 integrity-contract coverage gate, Ruff lint/format and strict mypy in CI run 52636836975 on commit 5204df74f89bc39fef9db8d99dce251dd09a213d. Stage 7.1 is accepted. Stage 7.2 may proceed as a separate chunk.
