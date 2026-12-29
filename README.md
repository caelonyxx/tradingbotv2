# Momentum Research Lab

Momentum Research Lab (MRL) is an offline historical quantitative research and market-simulation platform for systematic research on cryptocurrency spot instruments. It emphasizes immutable, point-in-time datasets, deterministic event processing, reproducible numerical computation and auditable experiments. It is not a live-trading system.

## Current project status

- Stages 1–3: accepted with documented limitations.
- Stage 4: accepted with documented limitations; chunks 4.1–4.5 merged and post-merge Python 3.11/3.12/3.13 CI passed.
- Stage 5: in progress. Chunks 5.1–5.3 (feature registry/orchestration, 28-day momentum strategy, and quantitative feature library) are implemented and have passed the Python 3.11/3.12/3.13 quality matrix. Chunk 5.4 is not started: D-042 records a Stage 1 versus Stage 5 completeness-policy conflict that requires owner resolution before multi-instrument portfolio proposals can be implemented.

See [Master Plan](MASTER_PLAN.md), [Stage 4 completion report](docs/stage-4/STAGE_4_COMPLETION_REPORT.md), the [Stage 5 readiness audit](docs/stage-5/00_STAGE_READINESS_AUDIT.md), and [Stage 5 implementation traceability](docs/stage-5/09_IMPLEMENTATION_TRACEABILITY.md).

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

The architecture is layered across configuration, domain, infrastructure, Stage 3 data ingestion/storage/metadata, and Stage 4 event scheduling/replay/computation. See [Architecture](ARCHITECTURE.md), [Decision Log](DECISIONS.md), [Stage 2 package architecture](docs/stage-2/01_PACKAGE_ARCHITECTURE.md), and the [roadmap reconciliation](docs/stage-2/00A_ROADMAP_RECONCILIATION.md).

## Scope and safety boundaries

The project uses public historical market data and local research/simulation workflows. Do not add private exchange endpoints, credentials, live order submission or real-money execution. Do not fabricate or silently repair observations, bypass point-in-time filters, or mutate immutable dataset revisions. The separate repository `gedon111/python-backtest-bot-research-purposes` is out of scope and must remain untouched.
