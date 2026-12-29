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
| 5 | Quantitative research and alpha engine: feature registry/library, 28-day momentum strategy and multi-instrument target proposals | **IN_PROGRESS — 5.1–5.4 accepted; Stage 5 final release remains separately gated** |

The detailed Stage 3 and Stage 4 specifications supplied for this project define their implementation chunks and boundaries. The owner has now supplied the authoritative Stage 5 specification; its readiness audit is recorded in `docs/stage-5/00_STAGE_READINESS_AUDIT.md`. Stage 5 extends the existing Stage 2–4 contracts and does not authorize Stage 6 behavior.

Stage 5.1 (feature registry/orchestration), 5.2 (28-day momentum migration) and 5.3 (quantitative feature library) have passed the complete Python 3.11, 3.12 and 3.13 quality matrix on 2026-12-29, including the full test suite, the Stage 5 feature coverage gate (96%), Stage 4 coverage gates, Ruff, formatting and strict mypy. Stage 5.4 was accepted and merged as PR #21 after the complete Python 3.11, 3.12 and 3.13 quality matrix passed on 2026-12-29, including the full test suite, the dedicated multi-instrument coverage gate, Ruff, formatting and strict mypy. Stage 1 invalid-instrument semantics govern allocation; STRICT_ALL_ELIGIBLE applies only to historical universe-membership evidence. Stage 5 final release remains separately gated.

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

## Stage 5 entry requirements

Before implementation begins, Stage 5 must have an approved specification that defines:

- Product purpose, users, research workflows and explicit exclusions.
- Quantitative and domain contracts, including units, precision, time and point-in-time semantics.
- Architecture boundaries and dependencies on the accepted Stage 2–4 interfaces.
- Data provenance, deterministic behavior, failure/recovery semantics and auditability requirements.
- Implementation chunks, traceability to requirements, and measurable acceptance gates.
- Supported Python matrix, quality/coverage thresholds, integration tests and reproducibility evidence.
- Explicit confirmation that the project remains offline research/simulation unless a separate mandate changes that boundary.

The owner-approved Stage 5 specification is authoritative. Chunk 5.1 (Feature Registry and Execution Framework) is accepted: PR #17 merged as `93ead35c2552ca16ded5ac4293512189934da08f`; post-merge main CI run `52423010642` passed on Python 3.11, 3.12 and 3.13. Validation included 667 tests, 98.74% Stage 5 feature-framework coverage, Stage 4 computation 96.75%, event engine 99.87%, scheduler 97.84%, replay 97.74%, Ruff lint/format and strict mypy. Chunk 5.2 (28-day momentum migration) is next and begins with a read-only audit of the original legacy implementation; Chunks 5.3 and 5.4 remain sequenced. Stage 6 is not started.

## Global release rules

- Do not modify the separate legacy research repository.
- Do not add private exchange endpoints, API keys or live trading.
- Do not silently repair, discard, forward-fill or overwrite source observations.
- Do not use floating-point Unix timestamps or binary floats for financial source parsing.
- Do not use Python's built-in hash for persistent identity.
- Do not bypass required checks or claim a stage passed while checks are queued, skipped or failing.
- Every dataset, run and replay must retain enough provenance to reproduce and audit it.
