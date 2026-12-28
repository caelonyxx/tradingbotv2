# Stage 4.1 — Event Schema and Synchronous Event Bus

## Scope and compatibility

Stage 4.1 extends the Stage 2 domain event vocabulary and the Stage 1 event-ordering contract. It reuses the existing EventType, EventId, RunId, SourceId, InstrumentId, TimestampNs and canonical JSON serialization primitives. engine.events.envelope is an engine-facing import path for the canonical domain.events.EventEnvelope; it does not define a second envelope.

The immutable envelope carries:
- run, event and correlation identities;
- event type, schema version, phase, producer category and optional instrument identity;
- source ID, source rank, source priority, source sequence, source record ordinal and internal ingest sequence;
- exchange, receive, physical ingest, logical availability, simulation barrier, decision, send and acknowledgement timestamps;
- a per-field ts_basis using SOURCE, SYSTEM, SIMULATED or UNAVAILABLE;
- idempotency and causation identities plus a category-specific typed payload.

Missing receive or exchange timestamps are represented as None with UNAVAILABLE basis. Historical daily bars use source sequence -1; this is a sentinel for an absent source sequence, not a fabricated sequence. Physical ingest_ts_ns is system provenance and is excluded from semantic content digests.

## Canonical ordering and identity

The Stage 1 total ordering key is:

    K = (barrier_ts_ns, source_priority, source_sequence, ingest_sequence)
    source_priority = phase * 1000 + source_rank
    0 <= source_rank <= 999

The event ID is the SHA-256 identity of (run_id, K, event_type, instrument_id). The registry verifies this identity before dispatch. Input ingest sequences are assigned only after deterministic source-record sorting; derived events receive the next ingest sequence in deterministic emission order. Corrected source revisions therefore receive distinct ingest sequences and event IDs.

The idempotency key is a separate source-record identity derived from source ID, canonical instrument ID, interval, source-record ID and source revision ID. A corrected source revision must use a distinct idempotency key. The semantic content digest includes event semantics and payload/provenance but excludes physical ingestion time and ordering counters, allowing a repeated delivery of the same source record to be recognized even if it is encountered at a different internal sequence.

## Typed payload registry and serialization

The explicit registry maps every supported EventType to a payload class, schema version and permitted producer category. It validates the envelope's producer category, canonical event ID, source/instrument reference, market-data idempotency key, event phase, schema version and payload type.

Market-data payloads are distinct:
- BAR_OPEN carries a canonical Stage 3 record reference and only the open price.
- BAR_CLOSE carries the immutable record reference and OHLCV values.
- trade, book-snapshot and book-delta events have their own typed schemas and sequence/book invariants.

Data-quality events have typed gap, invalid-observation, duplicate, stale-data, clock-anomaly and sequence-gap payloads. Feature, signal, target, portfolio, valuation, order, fill, risk and system/checkpoint/replay events have separate typed schemas reserved for later chunks; their presence does not implement strategy, portfolio or execution behavior.

The registry serializes events with canonical JSON and deserializes only registered envelope/payload schemas. Unknown fields, unknown event types, incompatible versions, unsupported payload types and malformed typed values fail closed.

## Synchronous bus and handler contract

Handlers are explicitly registered with stable identity, subscribed event types and integer priority. Invocation order is ascending priority, then lexicographic handler ID. The bus is synchronous and serial.

A handler returns a HandlerResult containing state-transition proposals and/or derived envelopes. Handlers do not commit shared state or perform external side effects. The authoritative coordinator owns state mutation and commits proposals only after every required handler succeeds.

Derived events must pass the registry, use the same run and correlation ID, set causation to the parent event ID, have unique identities, receive a strictly later ingest sequence and sort strictly after the parent event. An unhandled event is an explicit error. Handler exceptions, invalid results and invalid derived events abort dispatch and release the pending idempotency reservation.

## Transaction-aware idempotency

1. dispatch validates the envelope and reserves its event ID/idempotency key.
2. Repeated pending delivery is returned with an in-flight duplicate reason.
3. Handlers execute in stable order and return transition proposals.
4. The caller commits state proposals transactionally.
5. Only after that commit does the caller call EventBus.commit(result).
6. If the state transaction fails, the caller calls EventBus.abort(result); the event remains eligible for deterministic retry.

The ledger distinguishes event-ID duplicates from source-key duplicates and rejects changed content under a reused identity. Only committed entries are included in a versioned idempotency snapshot; pending reservations are not serialized as applied work. Retention is unlimited by default or explicitly bounded by FIFO entry count. Stage 4.3 persists the ledger with the corresponding state checkpoint.

## Public interfaces

- EventEnvelope, EventTimestampBasis, EventPhase, TimestampBasis.
- EventRegistry, EventDefinition, build_default_event_registry.
- EventBus, HandlerRegistration, HandlerResult, StateTransitionProposal.
- IdempotencyLedger, IdempotencySnapshot.
- canonical_event_id, market_data_event_id, market_data_idempotency_key, derived_event_id, decision_cycle_id.
- EventRegistry.serialize and EventRegistry.deserialize.

## Validation

Unit tests cover canonical ordering/identity, explicit timestamp provenance, source sequence sentinel handling, typed payload validation, complete taxonomy registration, producer/schema/payload validation, strict serialization round-trips, deterministic handler order, duplicate handler registration, pending/committed idempotency, integrity conflicts, rollback, and derived-event causality/order.

No scheduler, persistent journal, checkpoint store, stateful computation, strategy calculation, portfolio accounting, order execution or live connectivity is implemented in this chunk.
