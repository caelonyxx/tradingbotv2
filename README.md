# Momentum Research Lab

Momentum Research Lab (MRL) is a modular, deterministic research and market-simulation platform for systematic strategies on cryptocurrency spot instruments. It is for local research and simulation, not real-money execution.

## Development setup

Requires Python 3.11, 3.12, or 3.13.

```bash
python -m venv .venv
# Activate the environment using the command for your operating system.
python -m pip install --upgrade pip
python -m pip install -e ".[dev]"
```

Run quality checks:

```bash
python -m pytest
python -m ruff check .
python -m ruff format --check .
python -m mypy
```

## Architecture

The installable package uses a `src/` layout. Package version metadata has one source of truth in `src/momentum_research_lab/version.py`. Importing the package does not load configuration, create files, configure logging, access the network, or generate identifiers.

See [Stage 2 package architecture](docs/stage-2/01_PACKAGE_ARCHITECTURE.md) and [roadmap reconciliation](docs/stage-2/00A_ROADMAP_RECONCILIATION.md).

## Scope

This repository is the implementation target for Stage 2. The separate repository `gedon111/python-backtest-bot-research-purposes` is out of scope and must remain untouched. Stage 2 establishes package architecture, configuration, domain contracts, and infrastructure utilities; it does not implement data ingestion, exchange adapters, replay, strategy execution, accounting, matching, risk execution, or dashboards.
