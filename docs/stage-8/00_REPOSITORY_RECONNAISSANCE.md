# Stage 8 — Repository Reconnaissance and Verification Scope

**Project:** Momentum Research Lab / TradingBotV2  
**Stage:** 08 — Independent Validation, System Integrity & Release Certification  
**Baseline:** Stage 7 stacked acceptance branch, commit `355d1de8fb35318a05f4fa4b2c7c84765706841a`  
**Implementation boundary:** Offline historical research and simulation only

## 1. Repository inventory

The repository is a Python 3.11–3.13 src-layout package at `src/momentum_research_lab`. The committed `uv.lock` is authoritative; CI installs with `uv sync --locked --extra dev`. NumPy and SciPy are already declared dependencies. The existing quality pipeline runs the complete pytest suite, subsystem coverage gates, Ruff lint/format and strict mypy.

| Stage | Implemented owner | Primary verification surface |
|---|---|---|
| 1 | Accepted quantitative and architectural contracts; original Stage 1 prompt is retained in the project Library | `DECISIONS.md`, `ARCHITECTURE.md`, Stage 5 strategy contract, D-042 |
| 2 | Typed domain, configuration, serialization, hashing and infrastructure | `domain/`, `config/`, `infrastructure/` |
| 3 | Historical ingestion, data quality, immutable storage, PIT queries and instrument metadata | `data/ingestion/`, `data/quality/`, `data/storage/`, `data/instruments/` |
| 4 | Deterministic event bus, scheduler, journal/replay/checkpoint and numerical operators | `engine/`, `computation/` |
| 5 | Feature registry, 18 specified feature families, 28-day momentum strategy and multi-instrument target proposals | `features/`, `strategies/` |
| 6 | Decimal ledger/accounting, rebalancing, execution cost attribution, OMS and simulated fills | `portfolio/`, `execution/` |
| 7 | Portfolio constraints, causal covariance, optimization, independent risk validation | `optimization/` |

The Stage 1 source documentation is not mirrored under `docs/stage-1/` in this repository. The owner-supplied Stage 1 specification is available in the project Library. Its implemented downstream contracts are reflected in the current architecture, Stage 5/6/7 specifications and decision log. Stage 8 must retain traceability to that authoritative source rather than invent replacement Stage 1 rules.

## 2. Accepted contracts that govern verification

### 2.1 Domain and data

- Financial prices, quantities, fees, monetary values and ledger accounting use `Decimal`.
- Authoritative time and ordering use integer UTC epoch nanoseconds.
- Source observation time, source knowledge time, logical ingestion availability, processing time, decision time and execution time are distinct.
- PIT selection filters `knowledge_ts_ns <= decision_ts_ns` and `as_of_ingest_ns <= snapshot_cutoff_ns` before revision selection.
- Historical revisions are immutable. Missing observations are not silently filled or fabricated.
- Persistent identities use SHA-256 over canonical content, not Python's process-randomized `hash()`.

### 2.2 Event and computation

- Event dispatch is synchronous and serial; one coordinator owns state mutation.
- Event identity, idempotency, causation and correlation are separate.
- Scheduler ordering and barrier semantics are deterministic.
- Journals are append-only and hash chained. Replay/checkpoint recovery validates schema, identity and integrity.
- Stateful numerical operators expose warm-up, validity, reset, update and snapshot semantics. Float64 parity uses documented tolerances.

### 2.3 Strategy and portfolio

- The 28-day strategy is (C_t/C_{t-28}-1), requiring 29 contiguous completed closes. Exact positive Decimal sign means LONG; zero or negative means valid FLAT. Invalid is never FLAT.
- A signal is computed after a completed close and is eligible only at the next valid daily open, subject to availability and event phase.
- Stage 5.4 and ADR D-042 isolate instrument failures: invalid and FLAT instruments receive zero weight; valid LONG instruments remain independently eligible. No valid LONG means no proposal.
- Stage 7.2 requires an explicit typed `AlphaEstimate`; historical momentum is not silently reinterpreted as a calibrated expected return.
- Stage 7.3 independently recomputes risk, return, cost, turnover and objective, then re-evaluates Stage 7.1 constraints. It does not invent economic risk limits absent an approved policy.

### 2.4 Accounting and execution

- The Stage 6.1 ledger is the only owner of simulated cash and inventory.
- Weighted-average cost is authoritative. Buy fees are capitalized into cost basis; sell fees reduce net proceeds.
- NAV is total cash plus marked inventory. With no external cash flows, NAV less initial capital reconciles to realized plus unrealized PnL.
- Stage 6.2 plans immutable order intents using decision-close information and schedules next-open execution. Sells precede buys; actual post-sale cash governs buy scaling.
- Stage 6.3 separates commission, adverse price adjustment, spread and impact status, market movement and implementation shortfall without double counting.
- Stage 6.4 owns simulated order lifecycle and fill processing. No live order routing exists.

## 3. Verification targets for Stage 8

| Chunk | Independent evidence required |
|---|---|
| 8.1 | Direct-formula feature references; event/computation numerical checks; Decimal accounting reference scenarios; independent covariance, risk, turnover and eligibility calculations |
| 8.2 | Availability-aware temporal audits, future-only perturbation, event/decision/execution phase checks and PIT revision tests |
| 8.3 | Independent fill-to-ledger, cash, inventory, cost basis, fee, PnL, NAV and target-to-execution reconciliation |
| 8.4 | Malformed-input and failure-injection tests, numerical stress, sensitivity and research-selection diagnostics |
| 8.5 | Stable ordering, snapshot/replay parity, environment/configuration identity and full-run artifact reproduction |
| 8.6 | Evidence registry, severity policy, deterministic release decision, immutable manifest and final technical report |

Verification code must consume immutable snapshots and must not mutate production state or alter historical results.

## 4. Scope gaps and limitations found during reconnaissance

These are recorded as verification scope facts, not silently repaired by Stage 8:

1. **Legacy source parity:** the original legacy backtester source revision is not present in this repository. Stage 5 already records that mathematical parity against the accepted Stage 1 definition is established, but source-level legacy parity is not claimed.
2. **Performance analytics surface (reconnaissance snapshot):** the initial Stage 8 inspection found only an account-report projection and NAV/accounting calculations, with no dedicated historical backtest runner or complete performance-metrics subsystem. This gap was subsequently addressed by the separately scoped Stage 6.5 implementation in draft PR #38, independently validated on Python 3.11/3.12/3.13 (1,319 full-suite tests and 105 dedicated tests per version; 98.62% coverage). PR #38 is not yet integrated into this Stage 8 release-candidate branch, so Stage 1's CAGR, Sharpe, Sortino, drawdown, trade aggregation and benchmark calculations remain unavailable to this release candidate until integration and fresh Stage 8 verification.
3. **Calibrated alpha provider:** no production calibrated expected-return provider is present. Stage 7.2 correctly requires explicit `AlphaEstimate` records and fails closed without them.
4. **Historical universe evidence:** Stage 5 documents incomplete historical listing/status/constraint evidence for some instruments. Unknown evidence must remain unknown; it cannot be converted into a historical eligibility claim.
5. **Execution realism:** Stage 6 is deterministic historical simulation. It does not model venue queue position, opening depth or real fills and has no live exchange/broker connectivity.
6. **Stage 1 documentation mirror:** Stage 1 source files are in the Library rather than `docs/stage-1/`; the repository-local summary must not be mistaken for the complete original specification.

These limitations do not justify weakening verification. Where a mandatory criterion depends on unavailable functionality or evidence, the final decision must remain blocked or conditional rather than fabricate a pass.

## 5. Stage 7 baseline and branch state

Stage 7.1 and 7.2 have their acceptance reports and successful Python 3.11/3.12/3.13 CI evidence. Stage 7.3's code head `a6d3a211be61dacc784b0e9793ec16bc1ab154fd` passed workflow run `52487756051` on all three Python versions, including the dedicated 95% Stage 7.3 coverage gate, existing Stage 4–6 coverage gates, Ruff and strict mypy.

The stacked Stage 7 branch contains the Stage 7.3 acceptance report and combined Stage 7 acceptance report. PR #29 (Stage 7.2) and PR #30 (Stage 7.3, stacked on #29) remain open at this reconnaissance snapshot. The Stage 8 branch is therefore based on the stacked Stage 7 branch; Stage 8 implementation does not alter Stage 1–7 source modules. PR merge state is a repository workflow gate and must not be confused with code-level validation evidence.

## 6. Stage 8.1 implementation plan

1. Build a separate verification namespace for independent direct-formula references; do not import production calculation helpers into those references.
2. Independently verify the 18 Stage 5 feature definitions against the existing feature reference layer and production feature tests.
3. Add independent scalar reference checks for Stage 4 rolling mean, variance, covariance, EWMA, quantile and extrema behavior.
4. Add Decimal reference scenarios for weighted-average cost, fee treatment, realized/unrealized PnL and NAV conservation.
5. Add independent Stage 7 covariance, portfolio variance/volatility, component risk contribution, turnover and D-042 allocation checks.
6. Run the full repository test suite and all established coverage, lint, formatting and strict typing gates on Python 3.11, 3.12 and 3.13.
7. Publish an evidence report that explicitly lists verified formulas, unverified capabilities, numerical tolerances and every discrepancy. No discrepancy may be silently waived.

## 7. Non-negotiable boundaries

No strategy or feature families are added. No accepted calculation is rewritten to match its own reference. No historical result or ledger is modified. No live execution is introduced. No missing value, timestamp, spread, impact or alpha forecast is fabricated. No release certification is inferred from a green CI run alone.
