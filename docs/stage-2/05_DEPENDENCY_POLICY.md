# Stage 2.1 — Dependency Policy

## Supported environment

- Python: >=3.11,<3.14 (CI verifies 3.11, 3.12 and 3.13).
- Package metadata and dependency constraints: pyproject.toml.
- Resolver and lock format: Astral uv 0.10.0 (pinned in developer setup and CI).
- Committed resolution: repository-root uv.lock.

## Runtime dependencies

| Package | Constraint | Purpose | Owner |
|---|---|---|---|
| NumPy | >=1.26,<3 | Numerical foundation compatibility | Domain / future numerical modules |
| Pydantic | >=2.7,<3 | Strict typed configuration boundary | config |
| PyYAML | >=6,<7 | Safe YAML configuration loading | config |

## Development dependencies

| Package | Constraint | Purpose |
|---|---|---|
| coverage | >=7.5,<8 | Coverage measurement |
| Hypothesis | >=6.100,<7 | Property-based tests |
| mypy | >=1.10,<2 | Strict static type checking |
| pytest | >=8.2,<9 | Unit and integration tests |
| pytest-cov | >=5,<7 | pytest coverage integration |
| Ruff | >=0.5,<1 | Linting and formatting |
| types-PyYAML | >=6,<7 | YAML typing support |

The compatibility ranges in pyproject.toml describe supported upgrades. The committed uv.lock resolves exact versions and distribution hashes for the supported Python range. Dependency upgrades require an intentional lock refresh and a full CI matrix run.

## Canonical commands

    uv lock --check
    uv sync --locked --extra dev
    uv run --locked python -m pytest
    uv run --locked python -m ruff check .
    uv run --locked python -m ruff format --check .
    uv run --locked python -m mypy

Do not use an unlocked resolution in CI. Do not silently update uv.lock during ordinary test execution. Update the lock deliberately with uv lock, inspect the diff, then run all supported Python versions.

## Scope decisions

SciPy is not included until a Stage 2 module requires it. PyArrow/Parquet, exchange clients, database clients, web servers, matching engines and machine-learning dependencies are deferred to their owning stages. Stage 3 may add PyArrow and HTTP dependencies through an explicit pyproject change and a regenerated lock.

The PEP 517 build backend is declared separately in pyproject.toml; the lock is authoritative for project runtime and development dependency resolution. Build-backend version policy must be reviewed when packaging tooling is upgraded.

## Reproducibility consequences

The lock pins the full resolved project dependency graph, including transitive packages and artifact hashes. Experiment-level configuration hashes remain separate: they identify research configuration, not the Python environment. Run manifests must continue to record the code revision, Python version and installed software versions.
