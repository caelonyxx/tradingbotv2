# Stage 2.3 Completion Report

## Status

<badge>PASS</badge> **Implemented, validated and merged into main.**

GitHub Actions quality run: 52269746978, commit 9f5d9232b4b57c8ca188b88abb7cd3e637303cb0. Python 3.11, 3.12 and 3.13 all passed the complete locked-dependency quality job. PR #3 was merged as commit f44132863606b1713996105d60cc3109191aabb8.

## Delivered

- Strong identifier types and stable domain enums.
- Decimal financial primitives, currency-aware Money, basis points, integer ticks/lots, and UTC epoch-nanosecond timestamps.
- Immutable instrument identity/constraints/metadata, daily bars, strategy signals/targets, portfolio snapshots, order intents/reports/fills, experiment manifests, and event envelopes.
- Canonical deterministic JSON-compatible serialization with schema version 1.
- Unit and Hypothesis property tests, plus domain specification documentation.

## Contract decisions

- Daily bars use half-open intervals and cannot be available before their exclusive end timestamp.
- Metadata keeps valid-time and ingest-time separate; this chunk does not implement PIT query semantics.
- Identifiers preserve case after trimming and use a strict ASCII allowlist.
- Python datetime conversions preserve microsecond precision only; integer nanoseconds remain authoritative.
- Domain records use dataclasses; Pydantic remains at the configuration boundary.

## Validation

- Python 3.13: 47 tests passed.
- Python 3.11, 3.12 and 3.13: complete CI jobs passed.
- Ruff lint: passed.
- Ruff format check: passed.
- mypy: passed.
- Dependency resolution: locked through uv.lock.

## Exclusions

No ingestion, adapters, Parquet/Arrow persistence, PIT query engine, strategy calculations, portfolio valuation, accounting, OMS, event queue, or dispatcher is implemented.
