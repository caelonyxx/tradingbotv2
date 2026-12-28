# Stage 2.1 — Package Architecture

## Status

Chunk 2.1 implementation is scaffolded on the dedicated branch. The package was installed in editable mode and its five current tests passed in a local mirror of the authored files. A direct clone of the GitHub branch was unavailable because this execution environment could not resolve GitHub, so the test run is not represented as a run against a checked-out remote working tree. Ruff and mypy are not installed in this environment and remain unverified.

## Packaging

- Distribution name: `momentum-research-lab`.
- Import name: `momentum_research_lab`.
- Layout: setuptools PEP 517/518/621 with a `src/` package directory.
- Supported Python: 3.11 through 3.13.
- Version source: `src/momentum_research_lab/version.py`, read dynamically by setuptools.
- Editable development install: `python -m pip install -e ".[dev]"`.

## Initial dependency policy

| Package | Classification | Purpose |
|---|---|---|
| NumPy | Runtime | Numerical foundation compatibility |
| Pydantic v2 | Runtime | Typed configuration boundary in Chunk 2.2 |
| PyYAML | Runtime | Safe YAML configuration loading in Chunk 2.2 |
| pytest | Development | Unit and integration tests |
| Hypothesis | Development | Property-based tests |
| Ruff | Development | Linting and formatting |
| mypy | Development | Static type checking |
| coverage / pytest-cov | Development | Coverage measurement |

SciPy is not added until a Stage 2 implementation actually requires it. Arrow/Parquet, exchange, database, web, matching-engine, and machine-learning stacks are not pulled into this foundational package. Compatibility bounds are declared in pyproject.toml; uv.lock records the exact resolved graph and artifact hashes. CI uses uv sync --locked across Python 3.11–3.13.

## Package initialization contract

The package initializer exports only `__version__`. Importing the package must not:
- create or inspect project directories;
- load YAML or other configuration;
- configure logging;
- access the network;
- modify environment variables;
- generate random identifiers or experiment state.

## Dependency direction

The intended dependency direction for subsequent chunks is:

```text
application / orchestration (later stage)
    ├── config
    ├── domain
    └── infrastructure
config ──> standard library + Pydantic/YAML boundary
domain ──> standard library (and narrowly justified numerical primitives)
infrastructure ──> standard library + domain primitives where necessary
presentation ──> application-facing APIs; never imported by core packages
```

Domain code must not import infrastructure implementation or configuration-loading code. Configuration must not depend on strategy implementations. Infrastructure must not own financial business rules.

## Repository layout created in Chunk 2.1

```text
.
├── pyproject.toml
├── README.md
├── .gitignore
├── docs/stage-2/
│   ├── 00_REPOSITORY_AUDIT.md
│   ├── 00A_ROADMAP_RECONCILIATION.md
│   └── 01_PACKAGE_ARCHITECTURE.md
├── src/momentum_research_lab/
│   ├── __init__.py
│   └── version.py
└── tests/
    ├── architecture/test_package_layout.py
    └── unit/test_package_metadata.py
```

Future modules are intentionally not created as empty placeholders. Chunks 2.2–2.4 will add functioning configuration, domain, and infrastructure modules with their own tests.

## Developer workflow

1. Create and activate a Python 3.11–3.13 virtual environment.
2. Install `python -m pip install -e ".[dev]"`.
3. Run `python -m pytest`, `python -m ruff check .`, `python -m ruff format --check .`, and `python -m mypy`.
4. Keep public interfaces typed and documented.
5. Add tests alongside each behavior; do not mark a chunk complete until its acceptance criteria have actually passed.

## Versioning

The current initial version is `0.1.0`. Update only `version.py`; setuptools reads that value dynamically. A release/tagging policy and generated dependency lock remain open implementation tasks, not claims of completion.
