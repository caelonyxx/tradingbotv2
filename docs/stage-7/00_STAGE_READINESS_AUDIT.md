# Stage 7 — Repository Readiness and Interface Audit

**Project:** Momentum Research Lab / TradingBotV2  
**Repository:** caelonyxx/tradingbotv2  
**Baseline commit:** 859e9f75ea3f593f45098dd11a56ff6d1184f35f  
**Status:** Reconnaissance complete; Stage 7.1, including foundational integrity hardening, is accepted; Stage 7.2 is the next authorized chunk.

## 1. Repository state

The authoritative repository is a Python src-layout package at src/momentum_research_lab. The accepted Stage 1–6 implementation is present on main. The repository master plan records Stages 1–6 as complete with documented limitations; Stage 7 has not previously been implemented. No Stage 8 implementation is authorized before Stage 7 formally passes its acceptance gate.

The current Python compatibility range is 3.11–3.13. The locked CI workflow runs the complete pytest suite, Stage 4–6 coverage gates, Ruff lint, Ruff formatting and strict mypy. NumPy and SciPy are already declared project dependencies, so Stage 7.2 does not require introducing a second numerical stack.

## 2. Accepted interfaces to reuse

| Upstream owner | Existing interface | Stage 7 use |
|---|---|---|
| Stage 2 | InstrumentId, PortfolioWeight, Money, Currency, TimestampNs, canonical serialization | Exact identity, weight, money, time and serialization contracts |
| Stage 3 | InstrumentRegistry / InstrumentMetadataRecord and point-in-time lookup | Historical instrument identity, status and constraints; enforce knowledge and ingestion cutoffs |
| Stage 4 | Deterministic event/snapshot and replay infrastructure | Decision ordering, causality, replay identity and deterministic orchestration |
| Stage 5 | StrategyDecision and TargetPortfolioProposal | Alpha/decision validity, LONG/FLAT direction, proposal weights, dataset and feature lineage |
| Stage 6.1 | PortfolioAccount, AccountSnapshot, CashState, PositionState, LedgerState | Current NAV, available/reserved cash, holdings, inventory and immutable account state |
| Stage 6.2 | RebalancePlanner, target/current quantity resolution and execution constraints | Downstream proposal-to-intent boundary; do not duplicate actual quantity sizing |
| Stage 6.3 | ExecutionCostEngine, ExecutionCostTerms and ExecutionCostReport | Reuse cost assumptions/model identity; preserve estimated versus realized cost distinction |
| Stage 6.4 | OMS OrderRecord, FillRecord, lifecycle and reconciliation | Stage 6 remains the only owner of simulated orders, fills and ledger booking |

No new InstrumentId, timestamp, money, portfolio-ledger or execution model is required.

## 3. Precedence and failure-domain decisions

Stage 1 and ADR D-042 govern instrument-level allocation. Invalid instruments and valid FLAT instruments must have zero target weight; valid LONG instruments remain independently eligible. One invalid instrument must not suppress other valid LONG instruments. A no-valid-LONG state must be represented explicitly as no allocation. Stage 5 STRICT_ALL_ELIGIBLE applies only to historical universe-membership uncertainty and must not be reused as a portfolio-wide feature-validity policy.

Stage 7 produces allocation proposals only. It must not submit orders, mutate Stage 6 cash/inventory, alter fills, or bypass Stage 6 cost and accounting logic. Historical liquidity and cost assumptions must remain timestamped and attributable; daily OHLCV does not establish actual future fill capacity.

## 4. New Stage 7 boundaries

The initial Stage 7 package is momentum_research_lab.optimization. Stage 7.1 owns declarative constraints, preflight feasibility and candidate evaluation. Stage 7.2 will own causal return/covariance estimation, risk calculations and solver abstraction. Stage 7.3 will independently recompute critical metrics and make a separate risk decision. A later orchestration layer will connect these chunks to Stage 5 proposals and Stage 6 interfaces without mutating the ledger.

The Stage 7.1 implementation currently uses Stage 2 financial/time primitives and canonical serialization. Liquidity capacity is explicit and has an observation timestamp/source reference. Transition-cost estimates retain model ID/version, scenario and configuration hash. Stage 7.1 does not add dependencies.

## 5. Dependency and conflict assessment

- No circular dependency is required: optimization consumes domain, infrastructure serialization, Stage 5 proposal information and Stage 6 snapshots/cost estimates; Stage 6 does not import Stage 7.
- The accepted Stage 1 allocation precedence and ADR D-042 are compatible with the Stage 7 specification when instrument invalidity remains local.
- Stage 6's assumed full-fill and fixture-only partial-fill models do not provide an opening-depth or queue-position estimate. Stage 7 liquidity controls therefore require an explicit upstream capacity estimate and cannot manufacture one from candles.
- Stage 6.3 realized per-fill accounting and a Stage 7 transition-cost estimate are distinct. Stage 7 must retain estimate provenance and must not rewrite realized ledger costs.
- Cash feasibility at portfolio-proposal time is an estimate. Stage 6.2/6.4 remains authoritative at the execution boundary, including sell-first cash barriers, buy scaling and fill affordability.
- The supplied Stage 8 specification is recorded as future scope only. No Stage 8 code, verification registry or release certifier is implemented in this stage.

## 6. Post-acceptance foundational integrity hardening

The following foundational integrity hardening was completed and accepted after the original Stage 7.1 acceptance. Validation evidence for the revised contract is CI run 52636836975 on commit 5204df74f89bc39fef9db8d99dce251dd09a213d.

- Constraint thresholds and instrument bounds carry an explicit unit: portfolio weight, currency amount, or count. Currency-denominated rules declare the account NAV currency; incompatible or missing dimensions are rejected.
- Liquidity capacity distinguishes market observation time from logical information-availability time. Availability cannot precede observation and must be no later than the decision timestamp.
- Liquidity capacity retains a lowercase SHA-256-formatted source revision identifier in addition to a human-readable source reference. Stage 7.1 validates the identifier's format and provenance ordering; it does not independently hash or verify the external source bytes, which remain the responsibility of the ingestion/source adapter.
- CI executes a dedicated Stage 7.1 constraint coverage gate and runs on Stage 7 development branch pushes and pull requests.
- Historical Stage 5/6 release reports preserve their original acceptance evidence while explicitly identifying stage-progression statements that were superseded later.

Acceptance result: PASS. CI run 52636836975 passed the complete Python 3.11/3.12/3.13 matrix, full test suite, dedicated Stage 7.1 integrity-contract coverage threshold, all prior Stage 4–6 coverage gates, Ruff lint/format and strict mypy. Stage 7.2 is now authorized as a separate chunk.

## 7. Validation baseline and implementation sequence

The main-branch Stage 6 completion report records the accepted 6.1–6.4 gates and post-merge Python 3.11/3.12/3.13 CI success. The Stage 5 completion report and D-042 record establish the multi-instrument and invalid-instrument contracts.

Implementation remains strictly sequential:

1. Stage 7.1, including the subsequent foundational integrity hardening, passed its acceptance gate and is recorded in 02_CHUNK_7_1_ACCEPTANCE_REPORT.md.
2. Implement and independently verify 7.2.
3. Only after 7.2 passes, implement and independently verify 7.3.
4. Integrate, run full regression and produce the formal Stage 7 acceptance report.
5. Leave Stage 8 untouched until the Stage 7 acceptance gate is formally satisfied.
