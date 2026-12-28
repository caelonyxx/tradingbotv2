# Stage 2.4 — Infrastructure Utilities

**Status:** PASS — implemented, validated and ready to merge. GitHub Actions run 52273085256 passed on Python 3.11, 3.12 and 3.13. The suite reported 83 passing tests; Ruff lint, Ruff formatting and mypy all passed.
**Package:** momentum_research_lab.infrastructure

## Scope

This chunk provides shared technical services without adding market-data storage, exchange adapters, event dispatch, scheduling, retries, or orchestration.

## Error taxonomy

- ResearchLabError is the stable base exception with code, subsystem, sanitized context and recoverability metadata.
- Configuration, domain, serialization, infrastructure and integrity subclasses have stable error codes.
- Sensitive context keys and secret assignments in messages are redacted before exposure.
- Exceptions retain normal Python chaining; infrastructure boundaries wrap errors with the original exception as the cause.

## Structured logging

- Python's standard logging framework is used.
- JsonFormatter emits UTC timestamps, severity, logger name, message, execution identifiers and structured context.
- HumanReadableFormatter provides a concise UTC development format.
- log_context uses ContextVar for scoped context propagation.
- ContextualLoggerAdapter adds per-logger fields without mutable global dictionaries.
- configure_logging is explicit and idempotent; it replaces only handlers owned by MRL and does not configure logging during import.
- Sensitive structured fields and common secret assignments are redacted. Exception tracebacks remain available.

## Canonical serialization

- Infrastructure serialization delegates to the canonical domain serializer; it does not create a competing representation.
- Decimal values remain decimal strings, TimestampNs remains an integer, enums use stable values and UTC datetimes use an ISO-8601 Z suffix.
- JSON keys are sorted, UTF-8 encoding is fixed, and NaN/infinity or unsupported types are rejected.
- serialize_domain_record wraps dataclass records with the domain schema version and type name.

## Path management and atomic writes

- PathManager resolves relative paths under an explicit project root and rejects traversal.
- Resolving paths never changes the working directory and never creates directories implicitly.
- ensure_directory creates directories only when create=True.
- File and directory preconditions, readable files and writable directories have explicit failure behavior.
- atomic_write_bytes and atomic_write_text use a temporary sibling, flush/fsync and os.replace. Parent directories must already exist.

## Run context

- RunContext is immutable and contains RunId, optional ExperimentId, configuration SHA-256, software version, code revision when available, random seed, creation TimestampNs and Environment.
- create_run_context is the explicit construction boundary. It accepts injected clock and run identity for deterministic tests; otherwise it generates a unique UUID-backed RunId.
- No identifiers or timestamps are generated at import time.

## Software metadata

- collect_software_metadata captures application/Python versions, implementation, operating system, platform release, architecture, selected dependency versions and optional Git revision.
- Metadata collection uses local interpreter/package information only and does not access the network.
- Missing packages and unavailable Git metadata are represented explicitly.

## Reproducibility hashing

- sha256_bytes hashes exact bytes.
- sha256_file hashes files incrementally and does not load large files into memory.
- sha256_canonical hashes the canonical JSON representation of supported values.
- sha256_metadata provides the same stable canonical digest contract for software or run metadata.
- Persistent identifiers and content digests remain distinct.

## Validation coverage

Unit tests cover error identity and redaction, path traversal and explicit directory creation, run-context immutability and deterministic clock injection, offline metadata collection, canonical serialization, stable hashes, structured logging context propagation, idempotent logger configuration and traceback preservation.

## Dependency and side-effect boundaries

Only standard-library infrastructure is used beyond existing project configuration and domain primitives. No network access or filesystem mutation occurs at import time. File creation, logging configuration, run-context creation and metadata collection are explicit calls.
