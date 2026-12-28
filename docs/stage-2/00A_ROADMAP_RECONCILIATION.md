# Stage 2 Roadmap Reconciliation

## Decision

For Stage 2 implementation, the owner-approved detailed Stage 2 Core Software Foundation specification controls the internal Stage 2 chunk order:

1. Chunk 2.1 — Repository and package architecture.
2. Chunk 2.2 — Typed configuration framework.
3. Chunk 2.3 — Domain models and schema layer.
4. Chunk 2.4 — Infrastructure utilities.
5. Cross-module validation and Stage 2 documentation/reporting.

This is the sequence explicitly required by the Stage 2 specification's execution-order section.

## Reconciliation with the earlier Master Plan proposal

The earlier Stage 1 Master Plan labels Stage 2 “Domain and data” and proposes:
- 2.1 domain types, numeric types, configuration, import rules, lock file;
- 2.2 source adapters, validation, provenance;
- 2.3 point-in-time store and snapshots;
- 2.4 instrument metadata, universe, eligibility.

That breakdown was marked as a Stage 1 author proposal requiring owner approval, and it conflicts with the subsequently owner-approved Stage 2 specification's explicit chunk definitions and implementation boundary.

The approved Stage 2 specification therefore governs the current stage. Scope is reconciled as follows:

| Earlier proposal item | Stage 2 disposition |
|---|---|
| Domain/numeric types | Implement in detailed-spec Chunk 2.3, after package and configuration foundation |
| Configuration/import rules | Package/import architecture in 2.1; typed configuration in 2.2 |
| Lock file | Reproducible dependency resolution is required, but the lock format/tool must be selected and generated before claiming this requirement complete |
| Source adapters, validation, provenance | Defer; adapters and ingestion are expressly outside Stage 2 implementation scope |
| PIT store and snapshots | Defer; storage/repository and replay behavior are outside Stage 2 implementation scope. Preserve approved PIT contracts for later stages |
| Instrument metadata/universe/eligibility | Define canonical domain types in 2.3 only to the extent specified; do not implement universe discovery, data adapters, or eligibility processing |

## Non-negotiable Stage 1 constraints carried forward

The implementation must preserve the accepted Stage 1 contracts, including:
- PIT candidate filtering by knowledge time, immutable snapshot cutoff, and valid-time containment before revision selection;
- deterministic revision ordering with enforced immutable/non-null/unique record identity, otherwise explicit ambiguity failure;
- explicit ABSENT when no PIT candidate survives;
- causal BAR_OPEN eligibility, with no retroactive cancellation/repricing/resizing from BAR_CLOSE-only facts;
- no ASSUMED_STATIC fallback for missing instrument identity, listing bounds, or trading eligibility.

These constraints are domain and future-stage contracts. Chunk 2.1 does not implement a PIT store, execution engine, or instrument eligibility subsystem.

## Status

This reconciliation records the controlling sequence and scope boundary. It does not mark any Stage 2 chunk complete by documentation alone.
