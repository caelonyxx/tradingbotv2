# Stage 2 — Implementation Traceability

**Status:** Implemented requirements mapped; final CI acceptance pending.

| Requirement | Implementation | Public contract | Verification | Acceptance |
|---|---|---|---|---|
| 2.1 package layout | pyproject.toml; src/momentum_research_lab; version.py | Installable src-layout package; one version source | tests/architecture/test_package_layout.py; tests/integration/package/test_import_outside_repository.py | Pending full matrix |
| 2.1 import safety | package initializers and module boundaries | No import-time I/O, logger configuration or generated IDs | package import integration test; architecture checks | Pending full matrix |
| 2.1 dependency governance | pyproject.toml; uv.lock; .github/workflows/ci.yml | Locked dependency graph and Python 3.11–3.13 CI | uv sync --locked and full CI matrix | Pending full matrix |
| 2.2 typed configuration | config/models.py; config/loader.py; config/validation.py | Frozen Pydantic models, safe YAML, explicit precedence and validation | tests/unit/config; tests/integration/config | Pending full matrix |
| 2.2 configuration identity | config/hashing.py | SHA-256 configuration and research-configuration digests | tests/unit/config/test_hashing.py | Pending full matrix |
| 2.3 identifiers and primitives | domain/identifiers.py; domain/primitives.py; domain/enums.py | Stable identifiers, integer nanosecond timestamps and Decimal values | tests/unit/domain; tests/property/domain | Pending full matrix |
| 2.3 domain entities | domain/instruments.py; market_data.py; signals.py; portfolio.py; orders.py; experiments.py; events.py | Immutable typed domain records and explicit invariants | tests/unit/domain/test_domain_models.py | Pending full matrix |
| 2.3 canonical domain serialization | domain/serialization.py | Versioned canonical JSON representation | tests/unit/domain/test_domain_models.py | Pending full matrix |
| 2.4 error taxonomy | infrastructure/errors.py | Stable error codes, subsystem, recoverability and redacted context | tests/unit/infrastructure/test_errors.py | Pending full matrix |
| 2.4 structured logging | infrastructure/logging.py | JSON/text formatters, ContextVar context, idempotent explicit configuration | tests/unit/infrastructure/test_logging.py | Pending full matrix |
| 2.4 path management | infrastructure/paths.py; infrastructure/filesystem.py | Traversal-safe resolution, explicit directory creation and atomic writes | tests/unit/infrastructure/test_paths.py; test_filesystem.py | Pending full matrix |
| 2.4 run context | infrastructure/run_context.py; infrastructure/clock.py | Immutable run identity, config hash, software revision, seed and timestamp | tests/unit/infrastructure/test_run_context.py | Pending full matrix |
| 2.4 software metadata | infrastructure/metadata.py | Offline Python, OS, architecture, dependency and optional Git metadata | tests/unit/infrastructure/test_metadata.py | Pending full matrix |
| 2.4 reproducibility hashing | infrastructure/hashing.py | SHA-256 byte, file, canonical-object and metadata digests | tests/unit/infrastructure/test_infrastructure_hashing.py | Pending full matrix |
| 2.4 infrastructure serialization | infrastructure/serialization.py | Typed wrappers over canonical domain serialization | tests/unit/infrastructure/test_serialization.py | Pending full matrix |
| 2.5 cross-module integration | config + infrastructure + domain | Configuration hash and environment flow into immutable run context; logging and metadata retain provenance | tests/integration/infrastructure/test_infrastructure_context.py | Pending full matrix |
| 2.5 architecture boundaries | tests/architecture/test_package_layout.py | No presentation-layer dependencies or import-time side effects | architecture and import integration tests | Pending full matrix |

## Deliberate boundaries

- Stage 2 does not implement CSV ingestion, Binance retrieval, Parquet repositories, event queues, replay, stateful features or trading logic.
- Infrastructure serialization delegates to the domain canonical representation; it does not create a competing schema.
- Configuration owns configuration parsing and remains independent of infrastructure. The run-context boundary converts the configuration environment value to the domain environment enum explicitly.
- Metadata collection is offline and reports unavailable Git/package metadata explicitly.

## Acceptance rule

Every row must have passing automated verification before the Stage 2 completion report can declare PASS. A queued, skipped or unexecuted check is not a pass.
