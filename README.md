# Momentum Research Lab

Momentum Research Lab (MRL) is an offline historical quantitative research and market-simulation platform for systematic research on cryptocurrency spot instruments. It emphasizes immutable, point-in-time datasets, deterministic event processing, reproducible numerical computation and auditable experiments. It is not a live-trading system.

## Current project status

**The [Master Plan](MASTER_PLAN.md) is the authoritative source for stage status, acceptance decisions, and release evidence.** This section is a concise overview. If it disagrees with the Master Plan, the Master Plan takes precedence.

| Stage | Scope | Current status |
|---|---|---|
| 1 | Product scope, quantitative specification, architecture decisions, contracts and invariants | Complete with documented research-data and execution-model limitations |
| 2 | Python package, typed configuration, domain models and infrastructure utilities | Accepted with documented limitations; final cross-module CI passed on 2026-12-28 |
| 3 | Market-data ingestion, quality validation, historical adapter, immutable point-in-time storage and instrument metadata | Accepted with documented limitations; integrated chunks 3.1–3.5 and full CI matrix passed |
| 4 | Deterministic event processing, scheduling, journal/replay/checkpoints and stateful computation | Accepted with documented limitations; chunks 4.1–4.5 merged and post-merge Python 3.11/3.12/3.13 CI passed on 2026-12-29 |
| 5 | Quantitative research and alpha engine, including features, momentum strategy and multi-instrument target proposals | Complete with documented limitations; chunks 5.1–5.4 accepted and final release audit passed |
| 6 | Portfolio accounting and deterministic historical execution simulation | Complete with documented offline-simulation limitations; chunks 6.1–6.4 accepted and post-merge CI passed on Python 3.11/3.12/3.13 |
| 7 | Portfolio optimization and risk management | In progress; original 7.1 acceptance recorded, foundational hardening pending fresh revalidation; 7.2 and 7.3 pending |

### Current focus: Stage 7

- **7.1 — Portfolio constraints and feasibility:** original acceptance recorded in PR #28. A subsequent hardening patch adds typed threshold dimensions/currencies, logical liquidity availability and immutable source revision identity. The revised contract is pending a fresh full CI matrix and dedicated coverage gate.
- **7.2 — Covariance and optimization engine:** pending.
- **7.3 — Independent metric verification and risk decisions:** pending.
- **Stage 8:** deferred until all Stage 7 chunks and combined acceptance pass.

Historical acceptance counts and CI results describe their recorded runs, not the current live CI state.

### Acceptance records and implementation traceability

- [Master Plan](MASTER_PLAN.md) — authoritative stage status and release rules.
- [Architecture](ARCHITECTURE.md) and [Decision Log](DECISIONS.md) — system boundaries and accepted design decisions.
- [Stage 4 completion report](docs/stage-4/STAGE_4_COMPLETION_REPORT.md).
- [Stage 5 completion report](docs/stage-5/STAGE_5_COMPLETION_REPORT.md), [readiness audit](docs/stage-5/00_STAGE_READINESS_AUDIT.md), and [implementation traceability](docs/stage-5/09_IMPLEMENTATION_TRACEABILITY.md).
- [Stage 6 completion report](docs/stage-6/STAGE_6_COMPLETION_REPORT.md).
- [Stage 7 readiness audit](docs/stage-7/00_STAGE_READINESS_AUDIT.md) and [Chunk 7.1 acceptance report](docs/stage-7/02_CHUNK_7_1_ACCEPTANCE_REPORT.md).

## Development setup

Requires Python 3.11, 3.12, or 3.13.

```bash
python -m venv .venv
# Activate the environment using the command for your operating system.
python -m pip install uv==0.10.0
uv sync --locked --extra dev
```

Run quality checks:

```bash
uv run --locked python -m pytest
uv run --locked python -m ruff check .
uv run --locked python -m ruff format --check .
uv run --locked python -m mypy
```

## Architecture

The installable package uses a `src/` layout. Package version metadata has one source of truth in `src/momentum_research_lab/version.py`. Importing the package does not load configuration, create files, configure logging, access the network, or generate identifiers.

The system is layered across configuration, domain, infrastructure, Stage 3 data ingestion/storage/metadata, Stage 4 deterministic event processing, Stage 5 quantitative research and target proposals, and Stage 6 portfolio accounting/historical execution simulation. Stage 7 adds portfolio optimization and risk management on top of those foundations. Each stage's scope, dependencies and limitations are documented in the [Master Plan](MASTER_PLAN.md) and its linked stage records.

## Scope and safety boundaries

The project uses public historical market data and local research/simulation workflows. Do not add private exchange endpoints, credentials, live order submission or real-money execution. Do not fabricate or silently repair observations, bypass point-in-time filters, or mutate immutable dataset revisions.
