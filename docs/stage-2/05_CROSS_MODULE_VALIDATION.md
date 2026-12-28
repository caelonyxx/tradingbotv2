# Stage 2 — Cross-Module Validation and Integration

## Purpose

This document defines the integration boundary across the four approved Stage 2 chunks. It is a validation specification, not a claim that the validation suite has passed.

## Package responsibilities

| Package | Owns | Must not own |
|---|---|---|
| `config` | Strict typed configuration, YAML loading, validation, configuration hashes | Domain business rules, persistence, runtime orchestration |
| `domain` | Immutable domain records, identifiers, exact numeric primitives, serialization | Configuration loading, infrastructure I/O, adapters, execution |
| `infrastructure` | Clock implementations and explicit atomic filesystem utilities | Financial business rules, configuration policy, storage repositories |
| package root | Version export only | Import-time I/O, configuration loading, logging setup |

## Dependency direction

- Domain has no dependency on config or infrastructure.
- Config has no dependency on domain or infrastructure.
- Infrastructure may use domain primitives but must not depend on config.
- Application/orchestration and presentation layers are deferred and must depend inward rather than being imported by core packages.

Architecture tests enforce these package-level rules using source AST inspection.

## Cross-module invariants

1. Importing the package and its core subpackages must not create files, directories, logs, network connections, or mutate environment variables.
2. Configuration remains immutable after loading; canonical research hashes remain deterministic and exclude non-research operational settings as specified by the configuration contract.
3. Domain financial values remain Decimal-backed; UTC event timestamps remain epoch nanoseconds. Monotonic clock values are process-local elapsed-time values and must never be treated as UTC timestamps.
4. Filesystem writes are opt-in, atomic at the single-file replacement boundary, and do not create parent directories.
5. No Stage 2 package may silently implement PIT storage, source ingestion, exchange connectivity, strategy calculations, portfolio accounting, or order execution.

## Carried-forward Stage 1 contracts

Future PIT/data/execution work must preserve candidate filtering before revision selection using knowledge time, immutable snapshot cutoff, and valid-time containment; deterministic revision ordering with immutable, non-null, unique record identity; explicit `ABSENT` when no candidate survives; causal BAR_OPEN eligibility; and refusal to use `ASSUMED_STATIC` for missing identity/listing/trading eligibility.

Stage 2 establishes types and package boundaries only. It does not claim runtime PIT or execution enforcement.

## Validation commands

Run from a clean Python 3.11, 3.12, and 3.13 environment:

```bash
python -m pip install -e ".[dev]"
python -m pytest
python -m ruff check .
python -m ruff format --check .
python -m mypy
```

A successful Stage 2 gate requires all commands to exit successfully on all supported Python versions. A queued or absent CI run is not a pass. Test files and traceability rows are not evidence of execution.

## Known open items

- A fully resolved dependency lock artifact has not yet been selected or generated.
- Stage 2.2 and 2.3 validation status must be confirmed by CI, not inferred from authored tests.
- This integration chunk adds architecture/import-boundary checks but does not expand the system into data adapters or a PIT store.
