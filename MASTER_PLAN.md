# Momentum Research Lab — Master Plan

## Mission

Momentum Research Lab (MRL) is an offline historical quantitative research platform. It is designed to produce reproducible research experiments from versioned market-data snapshots, with explicit data provenance, point-in-time availability, deterministic event processing and independently verifiable numerical calculations.

Live exchange trading, private account access and live order submission are excluded from the current project mandate.

## Stage status

| Stage | Scope | Status |
|---|---|---|
| 1 | Product scope, quantitative specification, architecture decisions, contracts and invariants | Complete with documented research-data and execution-model limitations |
| 2 | Python package, typed configuration, domain models, infrastructure utilities and integration validation | PASS_WITH_DOCUMENTED_LIMITATIONS — final cross-module CI passed on 2026-12-28 |
| 3 | Market-data ingestion, quality validation, Binance Spot historical adapter, immutable Parquet/PIT storage and instrument metadata registry | PASS_WITH_DOCUMENTED_LIMITATIONS — 3.1–3.5 integrated; full CI matrix passed |
| 4 | Deterministic event bus, scheduler, journal/replay/checkpoints, stateful computation and numerical parity | **PASS_WITH_DOCUMENTED_LIMITATIONS — 4.1–4.5 merged; post-merge main Python 3.11/3.12/3.13 CI passed on 2026-12-29** |
| 5 | Quantitative research and alpha engine: feature registry/library, 28-day momentum strategy and multi-instrument target proposals | **COMPLETE WITH DOCUMENTED LIMITATIONS — 5.1–5.4 accepted; final release audit passed** |
| 6 | Portfolio accounting and deterministic historical execution simulation | **6.1–6.4 ACCEPTED; 6.5 HISTORICAL BACKTEST ORCHESTRATION & PERFORMANCE ANALYTICS AUTHORIZED / IN PROGRESS** |
| 7 | Portfolio optimization and risk management | **ACCEPTED — 7.1–7.3 and combined Stage 7 acceptance report accepted** |
| 8 | Independent validation, system integrity and release certification | **IMPLEMENTATION VALIDATED — full Python 3.11/3.12/3.13 matrix passed; platform release BLOCKED pending Stage 6.5 backtest analytics and other evidence gaps** |

The owner supplied the authoritative Stage 7 specification on 2026-12-29. Its repository and interface readiness audit is recorded in docs/stage-7/00_STAGE_READINESS_AUDIT.md. Stage 7.1 passed its acceptance gate in PR #28: CI run 52475915932 passed on Python 3.11, 3.12 and 3.13, with 1,274 full-suite tests passing on each version, all existing Stage 4–6 coverage gates passing, and Ruff lint/format plus strict mypy passing. The formal Stage 7.1 acceptance report is docs/stage-7/02_CHUNK_7_1_ACCEPTANCE_REPORT.md. Stage 7.2 was accepted in CI run 52482246727 on Python 3.11, 3.12 and 3.13, with 1,323 full-suite tests passing on each version and all existing Stage 4–6 coverage, Ruff lint/format and strict mypy gates passing. Its acceptance report is docs/stage-7/04_CHUNK_7_2_ACCEPTANCE_REPORT.md. Stage 7.3 was accepted in CI run 52487756051 on Python 3.11, 3.12 and 3.13, with the dedicated independent risk-validation module at 95.03% coverage, all existing Stage 4–6 coverage gates passing, and Ruff lint/format plus strict mypy passing. Its acceptance report is docs/stage-7/06_CHUNK_7_3_ACCEPTANCE_REPORT.md. The three Stage 7 chunks and the combined Stage 7 acceptance report (`docs/stage-7/07_STAGE_7_ACCEPTANCE_REPORT.md`) are accepted. Stage 8 is authorized and its owner-supplied specification is implemented as a stacked verification sequence.


The owner supplied the authoritative Stage 8 specification on 2026-12-29. Stages 8.1–8.6 are integrated in the final verification branch. GitHub Actions run 52534309371 passed on the exact validated code commit `135f9f9a3d4700954401d34cefac9573577ab783` on Python 3.11, 3.12 and 3.13: 1,512 full-suite tests passed on each version; all existing and Stage 8 coverage gates, Ruff lint/format and strict mypy passed. The integrated Stage 8.3 cross-stage reconciliation module achieved 99.82% coverage against a 95% gate. Stage 8.6 evidence, registry and certification coverage was 96.70% combined (certification 96%, evidence 100%, registry 97%). The implementation and its available-surface tests are validated, but **the full research-platform release decision is BLOCKED, not CERTIFIED**. Stage 4 is accepted and its scope does not include portfolio backtest orchestration. The required Stage 6.5 historical backtest/equity-curve/trade-aggregation/performance-metrics layer was absent at the time of this Stage 8 run and remains HIGH severity / INDETERMINATE until the separately authorized Stage 6.5 extension passes and is integrated. Daily-only temporal verification does not establish multi-timeframe behavior; Stage 8.4 also records unavailable experiment-registry, multiple-testing and walk-forward selection services. Stage 8.3 records the missing Stage 7 optimizer-to-Stage 6 execution link as INDETERMINATE rather than changing accepted production contracts. The final decision and supporting evidence are in `docs/stage-8/15_STAGE_8_FINAL_RELEASE_DECISION.md`. Stage 8 does not authorize live trading or deployment.

The detailed Stage 3 and Stage 4 specifications supplied for this project define their implementation chunks and boundaries. The owner has now supplied the authoritative Stage 5 specification; its readiness audit is recorded in `docs/stage-5/00_STAGE_READINESS_AUDIT.md`. Stage 5 extends the existing Stage 2–4 contracts and does not authorize Stage 6 behavior.

Stage 5.1 (feature registry/orchestration), 5.2 (28-day momentum migration) and 5.3 (quantitative feature library) have passed the complete Python 3.11, 3.12 and 3.13 quality matrix on 2026-12-29, including the full test suite, the Stage 5 feature coverage gate (96%), Stage 4 coverage gates, Ruff, formatting and strict mypy. Stage 5.4 was accepted and merged as PR #21. The final Stage 5 release audit is recorded in `docs/stage-5/STAGE_5_COMPLETION_REPORT.md`. Post-merge main CI run `52441966481` completed successfully on Python 3.11, 3.12 and 3.13; all jobs passed, including the full test suite, Stage 5 feature and multi-instrument coverage gates, Stage 4 coverage gates, Ruff lint/format and strict mypy. Stage 1 invalid-instrument semantics govern allocation; STRICT_ALL_ELIGIBLE applies only to historical universe-membership evidence. Stage 5 is complete with documented research-data and legacy-source limitations. The owner supplied the authoritative Stage 6 specification on 2026-12-29. Stage 6 is historical deterministic simulation only and explicitly excludes live trading. The Stage 6 readiness audit is recorded in `docs/stage-6/00_STAGE_READINESS_AUDIT.md`; chunk 6.1 is recorded in `docs/stage-6/01_PORTFOLIO_LEDGER_AND_ACCOUNTING.md`.

## Stage 1 baseline

- Initial market: explicitly configured Binance Spot cryptocurrency pairs.
- Initial interval: UTC daily bars.
- Financial values: Decimal at domain and ingestion boundaries.
- Time values: integer UTC epoch nanoseconds.
- Research data must preserve source provenance and point-in-time availability.
- Strategy decisions must not observe future data.
- Missing observations must not be silently forward-filled or fabricated.
- Research datasets and revisions are immutable.
- Event processing and replay must be deterministic.
- The system is a research/simulation platform, not a live trading system.

The original Stage 1 source documents and completion report remain in the user's project Library. Repository-local operational summaries are maintained in ARCHITECTURE.md and DECISIONS.md.

## Stage 2 completion gate

Stage 2 is accepted only when the complete Python 3.11, 3.12 and 3.13 CI matrix passes, including pytest, Ruff lint, Ruff format check and mypy, using the committed uv.lock. All Stage 2 implementation chunks and cross-module integration tests must be represented in the traceability matrix.

## Stage 3 implementation plan

1. 3.1 CSV and historical archive ingestion.
2. 3.2 Data-quality, validation, anomaly and quarantine engine.
3. 3.3 Read-only Binance Spot historical archive and REST adapter.
4. 3.4 Immutable Parquet/Arrow datasets, manifests, catalog and point-in-time queries.
5. 3.5 Time-versioned instrument metadata registry.

Stage 3 must reuse Stage 2 identifiers, timestamp and Decimal primitives, domain market-data entities, serialization and infrastructure services. It must evolve existing schemas explicitly rather than create competing domain types.

## Stage 4 implementation plan

1. 4.1 Typed event schemas and synchronous event bus.
2. 4.2 Deterministic scheduler, queue, simulation clock and barriers.
3. 4.3 Append-only event journal, replay, checkpoints and recovery.
4. 4.4 Stateful computation and rolling/incremental operators.
5. 4.5 Independent numerical references and reproducibility/parity validation.

Stage 4's authoritative state-transition path remains single-threaded. Event order, event-time/processing-time semantics, idempotency, checkpoint boundaries and numerical tolerances must be explicit. Accepted Stage 4 limitations are recorded in `docs/stage-4/STAGE_4_COMPLETION_REPORT.md`.

## Stage 6 implementation plan

1. 6.1 Portfolio ledger and financial accounting: Decimal cash/inventory, weighted-average cost, PnL, NAV, append-only journal, snapshots and reconciliation.
2. 6.2 Rebalancing and execution timing: Stage 5 target proposals to deterministic next-open order intents, historical constraints, sell-first ordering and cash scaling.
3. 6.3 Transaction-cost framework: per-fill commission, adverse slippage, explicit spread/impact status and implementation-shortfall attribution.
4. 6.4 Order lifecycle and fill simulation: deterministic OMS state machine, next-open fill model, partial-fill fixtures, cancel/replace races, idempotency and ledger reconciliation.

Stage 6 must reuse accepted Stage 2 domain types, Stage 3 point-in-time market data/metadata, Stage 4 event/replay infrastructure and Stage 5 target proposals. It remains an offline simulation; no private exchange connectivity, credentials or real order routing are permitted. The Stage 6.1 ledger has a dedicated 98% coverage gate and is accepted/merged in PR #23. Stage 6.2 is accepted/merged in PR #24 with a dedicated 95% execution-planning coverage gate (96.11% achieved). Post-merge main CI run `52454196519` passed on Python 3.11, 3.12 and 3.13. Chunk 6.3 is accepted/merged in PR #26 with passing post-merge CI and 99.58% dedicated cost-model coverage. Chunk 6.4 implementation and validation are complete in PR #27. The full Python 3.11/3.12/3.13 matrix passed, dedicated OMS coverage reached 97.77% against the unchanged 95% gate, Stage 4 event-payload coverage reached 99.58%, Stage 4 replay coverage reached 99.78%, and Ruff lint/format plus strict mypy passed. The design, limitations and validation record are in `docs/stage-6/04_ORDER_LIFECYCLE_AND_FILL_SIMULATION.md`. Stage 6 is complete with documented limitations: it remains an offline historical simulation, does not model venue queue position or opening depth, and does not connect to a live broker or exchange. The consolidated acceptance record is `docs/stage-6/STAGE_6_COMPLETION_REPORT.md`. Post-merge main CI run `52470079483` passed on Python 3.11, 3.12 and 3.13, including all Stage 5/6 and Stage 4 coverage gates, Ruff lint/format and strict mypy.

## Stage 5 entry requirements

Before implementation begins, Stage 5 must have an approved specification that defines:

- Product purpose, users, research workflows and explicit exclusions.
- Quantitative and domain contracts, including units, precision, time and point-in-time semantics.
- Architecture boundaries and dependencies on the accepted Stage 2–4 interfaces.
- Data provenance, deterministic behavior, failure/recovery semantics and auditability requirements.
- Implementation chunks, traceability to requirements, and measurable acceptance gates.
- Supported Python matrix, quality/coverage thresholds, integration tests and reproducibility evidence.
- Explicit confirmation that the project remains offline research/simulation unless a separate mandate changes that boundary.

The owner-approved Stage 5 specification is authoritative. Chunks 5.1–5.4 are accepted and merged; see `docs/stage-5/STAGE_5_COMPLETION_REPORT.md` for final evidence and limitations.

## Global release rules

- Do not modify the separate legacy research repository.
- Do not add private exchange endpoints, API keys or live trading.
- Do not silently repair, discard, forward-fill or overwrite source observations.
- Do not use floating-point Unix timestamps or binary floats for financial source parsing.
- Do not use Python's built-in hash for persistent identity.
- Do not bypass required checks or claim a stage passed while checks are queued, skipped or failing.
- Every dataset, run and replay must retain enough provenance to reproduce and audit it.
