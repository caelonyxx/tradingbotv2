# Stage 8.5 — Determinism and Reproducibility

**Chunk:** 8.5  
**Branch:** `stage-8/chunk-8.5-reproducibility`  
**Authority:** Stage 8 planned verification sequence in `00_REPOSITORY_RECONNAISSANCE.md` §3 and `01_VERIFICATION_ARCHITECTURE.md` independence/evidence rules.

## 1. Objective

Bind a completed verification replay to its exact run context, code revision, full and research configuration identities, locked dependencies, software environment, dataset revisions, random seed, numerical/operator versions, ordered input events, final state and output artifacts. The result must distinguish run-specific audit identity from cross-run reproduction identity.

## 2. Required provenance

A reproducibility manifest requires:

- Full lowercase Git commit SHA and validated full/research configuration SHA-256 digests.
- Exact `uv.lock` bytes hashed with SHA-256.
- Python implementation/version, OS/platform/architecture, application version and installed package versions.
- Explicit NumPy and SciPy versions matching the replay manifest.
- Dataset revision IDs, random seed, event-ordering policy, scheduler version and operator versions.
- Complete `VERIFICATION` replay with successful expected/final state digest parity and zero failed events.
- Ordered processed event IDs paired one-for-one with their SHA-256 content digests.
- Final state SHA-256 and at least one named, repository-relative artifact with exact byte size and SHA-256.

Missing or inconsistent required provenance rejects manifest creation; it is not silently filled from ambient guesses.

## 3. Identity model

### 3.1 Full manifest identity

The canonical manifest includes run ID, experiment ID, creation timestamp, verified replay manifest and journal identity, environment, inputs, state and artifact digests. Its SHA-256 is the immutable identity of that run record.

### 3.2 Cross-run reproduction fingerprint

The reproduction fingerprint excludes run ID, experiment ID, creation timestamp and run-specific replay/journal hashes. It retains code/configuration/dependency/software identity, dataset revisions, seed, ordering and operator versions, ordered event IDs and event-content digests, final state digest and artifact digests.

Two independent runs may share a reproduction fingerprint only when their result-affecting provenance and outputs match. A changed input event, lockfile, config, code, numerical environment, final state or artifact must change the fingerprint.

## 4. Stable ordering and artifact checks

- Event ordering keys must produce the same sorted sequence regardless of insertion order.
- Dataset revision IDs, package versions, numerical library versions, operator versions and artifact names are canonicalized into sorted unique tuples.
- Processed event order is preserved; it is not sorted away.
- Artifact paths must be normalized relative paths. Absolute paths, traversal components and platform-specific separators are rejected.
- Artifact verification checks both exact byte size and SHA-256.

## 5. Determinism limits

The existing configuration explicitly states that deterministic mode is not a bitwise promise. This chunk records software/platform identity and checks exact replay parity within the same declared environment; it does not promise bitwise-identical floating-point outputs across different CPU architectures, BLAS implementations, Python builds or hardware. Any such cross-environment equivalence remains unverified unless a separate numerical tolerance contract exists.

## 6. Acceptance evidence

1. Full manifest bytes and hashes are stable for identical inputs.
2. Run-specific IDs/timestamps change the full manifest identity but do not change the reproduction fingerprint when all result-affecting evidence is unchanged.
3. Any result-affecting provenance, ordered event content, final state or artifact change changes the reproduction fingerprint.
4. Incomplete replay, failed parity, missing lockfile, missing artifacts, missing NumPy/SciPy versions, mismatched source/config/seed/version metadata or invalid event digests fail closed.
5. Artifact verification rejects absent or modified content.
6. Full Python 3.11/3.12/3.13 regression, Stage 8.1–8.4 and all existing coverage gates, Ruff, formatting and strict mypy pass.

## 7. Explicit exclusions

This chunk does not guarantee bitwise equivalence across heterogeneous hardware, fetch external market data, create a live deployment attestation, or certify full Stage 8 release readiness. The Stage 4 backtesting/performance gap remains mandatory and unresolved.
